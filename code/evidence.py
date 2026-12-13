"""Read-only evidence layer for the December 2026 "Are the Campaigns Working?" challenge.

Every accessor answers a question using only records dated on or before the case's
``as_of``. Nothing here writes to ``dataset/``; SQLite files are opened with
``mode=ro``. Rules and their evidence: ``code/SPEC.md``.

Stdlib only. The planner is deliberately not part of this module.
"""

from __future__ import annotations

import csv
import pathlib
import re
import sqlite3
from collections import defaultdict

from terms import is_refill

DATASET = pathlib.Path(__file__).resolve().parent.parent / "dataset"

TABLES = {
    "ad_limits",
    "ab_tests",
    "ads",
    "case_scopes",
    "delivery_report",
    "outcome_reports",
    "secondary_reports",
    "video_segment_metrics",
}

# "…are $22 per qualifying unit for ad_09 and $25 for ad_11" (SPEC §4)
_STATED_TERMS = re.compile(r"\$([0-9]+(?:\.[0-9]+)?)\s+(?:per\s+qualifying\s+unit\s+)?for\s+(ad_\d+)")
# "Contribution is $9.20 per qualifying order" (SPEC §4, reservation cases)
_CONTRIBUTION = re.compile(r"Contribution is \$([0-9]+(?:\.[0-9]+)?) per qualifying order")


def _rows(conn, sql, params=()):
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(sql, params)]


class Evidence:
    """Lazy, read-only view over the dataset. Reuse one instance per run."""

    def __init__(self, dataset: pathlib.Path = DATASET):
        self.dataset = pathlib.Path(dataset)
        self._conns: dict[str, sqlite3.Connection] = {}
        self._requests: dict[str, dict] | None = None
        self._samples: dict[str, dict] | None = None
        self._scopes: dict[str, list[dict]] | None = None
        self._deliveries: list[dict] | None = None
        self._outcomes: list[dict] | None = None
        self._secondary: list[dict] | None = None
        self._limits: list[dict] | None = None
        self._ab: list[dict] | None = None
        self._segments: list[dict] | None = None

    # ---------------------------------------------------------------- loaders

    def _table(self, name: str) -> list[dict]:
        if name not in TABLES:
            raise ValueError(f"unknown table {name!r}")
        if name not in self._conns:
            self._conns[name] = sqlite3.connect(
                f"file:{self.dataset / (name + '.sqlite')}?mode=ro", uri=True
            )
        return _rows(self._conns[name], f"SELECT * FROM {name}")

    def _read(self, attr: str, name: str) -> list[dict]:
        cached = getattr(self, attr)
        if cached is None:
            cached = self._table(name)
            setattr(self, attr, cached)
        return cached

    def _csv(self, filename: str) -> dict[str, dict]:
        if "sample" in filename:
            if self._samples is None:
                with open(self.dataset / filename, encoding="utf-8", newline="") as fh:
                    self._samples = {r["case_id"]: r for r in csv.DictReader(fh)}
            return self._samples
        if self._requests is None:
            with open(self.dataset / filename, encoding="utf-8", newline="") as fh:
                self._requests = {r["case_id"]: r for r in csv.DictReader(fh)}
        return self._requests

    def request(self, case_id: str, sample: bool = False) -> dict:
        return self._csv("sample_marketing_requests.csv" if sample else "marketing_requests.csv")[case_id]

    def requests(self, sample: bool = False) -> list[dict]:
        return list(self._csv("sample_marketing_requests.csv" if sample else "marketing_requests.csv").values())

    # ---------------------------------------------------------------- catalog

    def scopes(self, case_id: str) -> list[dict]:
        if self._scopes is None:
            self._scopes = defaultdict(list)
            for row in self._table("case_scopes"):
                if row["case_id"]:
                    self._scopes[row["case_id"]].append(row)
        return list(self._scopes.get(case_id, []))

    def scope(self, scope_id: str) -> dict | None:
        for row in self._table("case_scopes"):
            if row["scope_id"] == scope_id:
                return row
        return None

    def deliveries(self, scope_id: str, as_of: str | None = None) -> list[dict]:
        rows = self._read("_deliveries", "delivery_report")
        return [
            r
            for r in rows
            if r["scope_id"] == scope_id and (as_of is None or r["delivery_date"] <= as_of)
        ]

    def pairs(self, case_id: str) -> list[tuple[str, str]]:
        """Every (ad_id, scope_id) that ran in one of the case's scopes, before cutoff filters."""
        seen = set()
        for scope in self.scopes(case_id):
            for delivery in self.deliveries(scope["scope_id"]):
                seen.add((delivery["ad_id"], scope["scope_id"]))
        return sorted(seen)

    def ad(self, ad_id: str) -> dict | None:
        for row in self._table("ads"):
            if row["ad_id"] == ad_id:
                return row
        return None

    # ---------------------------------------------------------------- metrics

    def slot(self, ad_id: str, scope_id: str, req: dict) -> dict:
        """Spend, primary, and secondary for one ad in one scope at ``req['as_of']``."""
        as_of = req["as_of"]
        deliveries = [
            d for d in self.deliveries(scope_id, as_of) if d["ad_id"] == ad_id
        ]
        spend, primary, secondary = self._facts(deliveries, req)

        scope = self.scope(scope_id) or {}
        limit = self.ad_limit(ad_id, scope_id, as_of)
        return {
            "ad_variant_id": ad_id,
            "scope_id": scope_id,
            "deliveries": sorted(d["delivery_id"] for d in deliveries),
            "spend_usd": spend,
            "qualifying_outcomes": primary.pop("outcomes"),
            "primary": primary,
            "secondary": secondary,
            "scope_cap_usd": scope.get("max_spend_usd"),
            "ad_limit_usd": limit["max_spend_usd"] if limit else None,
            "eligible": scope.get("eligible") == 1,
        }

    def _facts(self, deliveries: list[dict], req: dict) -> tuple[float, dict, dict]:
        """Aggregate spend, primary, and secondary over one or more deliveries."""
        as_of = req["as_of"]
        ids = {d["delivery_id"] for d in deliveries}
        spend = round(sum(float(d["spend_usd"] or 0) for d in deliveries), 2)
        rows = [
            r
            for r in self._read("_outcomes", "outcome_reports")
            if r["delivery_id"] in ids
            and r["stage"] == "outcome"
            and r["event"] == req["success_event"]
            and r["reported_on"] <= as_of
            and not is_dashboard_export(r)
        ]
        return (
            spend,
            self._primary_metric(req, spend, latest_per_delivery(rows)),
            self._secondary_metric(req, ids),
        )

    def _primary_metric(self, req: dict, spend: float, rows: list[dict]) -> dict:
        counts = [r["count"] for r in rows if r["count"] is not None]
        if not rows:
            status = "unavailable"
        elif counts and len(counts) < len(rows):
            # Mixed pending + confirmed deliveries: spend spans the whole slot while only
            # part of the outcomes are confirmed, so a per-outcome value would be wrong.
            status = "partial_window"
        elif counts:
            status = "confirmed"
        else:
            status = "pending"
        outcomes = sum(counts) if status == "confirmed" else None

        objective = req["objective"]
        value, unit = None, "USD"
        if status == "confirmed":
            if objective == "cost_per_outcome":
                value = round(spend / outcomes, 2) if outcomes else None
                status = "confirmed" if outcomes else "unavailable"
            elif objective == "net_value":
                stated = req.get("outcome_value_usd", "").strip()
                value = round(outcomes * float(stated) - spend, 2) if stated else None
            elif objective == "max_confirmed_outcomes":
                value, unit = outcomes, "count"
            else:
                raise ValueError(f"unknown objective {objective!r}")
            if value is None:
                status = "unavailable"
        return {"name": objective, "value": value, "unit": unit, "status": status,
                "outcomes": outcomes}

    def _secondary_metric(self, req: dict, ids: set[str]) -> dict:
        as_of = req["as_of"]
        rows = latest_per_delivery(
            r
            for r in self._read("_secondary", "secondary_reports")
            if r["delivery_id"] in ids
            and r["metric"] == req["secondary_metric"]
            and r["reported_on"] <= as_of
        )
        usable = [r for r in rows if r["numerator"] is not None]
        numerator = sum(r["numerator"] for r in usable)
        denominator = sum(r["denominator"] for r in usable)
        if not rows:
            value, status = None, "unavailable"
        elif not usable:
            value, status = None, "pending"
        elif not denominator:
            value, status = None, "unavailable"
        else:
            value, status = round(numerator / denominator * 100, 2), "confirmed"

        operator, limit = req["secondary_operator"].strip(), float(req["secondary_limit_pct"])
        if value is None:
            meets = None
        elif operator == "<=":
            meets = value <= limit + 1e-9
        elif operator == ">=":
            meets = value >= limit - 1e-9
        else:
            raise ValueError(f"unknown secondary operator {operator!r}")
        return {
            "name": req["secondary_metric"],
            "value": value,
            "unit": "percent",
            "status": status,
            "operator": operator,
            "limit": limit,
            "meets_limit": meets,
            "numerator": numerator if usable else None,
            "denominator": denominator if usable else None,
        }

    # ------------------------------------------------------------------ caps

    def ad_limit(self, ad_id: str, scope_id: str, as_of: str) -> dict | None:
        """Limit row in force at ``as_of``: latest effective + published on or before it."""
        rows = [
            r
            for r in self._read("_limits", "ad_limits")
            if r["ad_id"] == ad_id
            and r["scope_id"] == scope_id
            and r["effective_on"] <= as_of
            and r["reported_on"] <= as_of
        ]
        if not rows:
            return None
        return max(rows, key=lambda r: (r["effective_on"], r["reported_on"]))

    def allocation_bound(self, slot: dict) -> float | None:
        """Cap on a funded pair: shared scope cap and ad limit, budget excluded (SPEC §6)."""
        bounds = [b for b in (slot["scope_cap_usd"], slot["ad_limit_usd"]) if b is not None]
        return min(bounds) if bounds else None

    def reservation_terms(self, ad_id: str, scope_id: str, as_of: str) -> dict | None:
        """Signed per-order contribution for a full-block reservation (SPEC §4)."""
        row = self.ad_limit(ad_id, scope_id, as_of)
        if row is None:
            return None
        match = _CONTRIBUTION.search(row["reason"] or "")
        if not match:
            return None
        return {
            "ad_variant_id": ad_id,
            "scope_id": scope_id,
            "price_usd": row["max_spend_usd"],
            "contribution_per_order_usd": float(match.group(1)),
            "limit_id": row["limit_id"],
        }

    @staticmethod
    def stated_contribution_terms(question: str) -> dict[str, float]:
        """Contribution per unit stated in the request text, keyed by ad id (SPEC §4)."""
        return {ad: float(value) for value, ad in _STATED_TERMS.findall(question)}

    # ----------------------------------------------------------- comparisons

    def comparison(self, comparison_id: str) -> dict:
        rows = [r for r in self._read("_ab", "ab_tests") if r["comparison_id"] == comparison_id]
        if not rows:
            raise KeyError(comparison_id)
        arms: dict[str, list[str]] = defaultdict(list)
        for row in sorted(rows, key=lambda r: (r["arm_id"], r["reported_on"])):
            arms[row["arm_id"]].append(row["delivery_id"])
        return {
            "comparison_id": comparison_id,
            "varied": [rows[0]["changed_element"]],
            "held_fixed": rows[0]["held_fixed"],
            "reported_on": max(r["reported_on"] for r in rows),
            "arms": {arm: sorted(ids) for arm, ids in arms.items()},
        }

    def arm_totals(self, comparison_id: str, req: dict) -> dict:
        """Pooled spend/outcomes/secondary per arm; refills and post-cutoff rows are excluded."""
        by_id = {r["delivery_id"]: r for r in self._read("_deliveries", "delivery_report")}
        as_of = req["as_of"]
        arms: dict[str, list[str]] = defaultdict(list)
        for row in self._read("_ab", "ab_tests"):
            if row["comparison_id"] != comparison_id or row["reported_on"] > as_of:
                continue
            if is_refill(row["assignment_method"]):
                continue
            arms[row["arm_id"]].append(row["delivery_id"])
        result = {}
        for arm, ids in sorted(arms.items()):
            deliveries = [by_id[i] for i in ids if i in by_id and by_id[i]["delivery_date"] <= as_of]
            spend, primary, secondary = self._facts(deliveries, req)
            result[arm] = {
                "deliveries": sorted(ids),
                "pooled": len(deliveries) > 1,
                "spend_usd": spend,
                "qualifying_outcomes": primary["outcomes"],
                "cost_per_outcome": primary["value"] if req["objective"] == "cost_per_outcome" else
                (round(spend / primary["outcomes"], 2) if primary["outcomes"] else None),
                "secondary_value": secondary["value"],
                "secondary_status": secondary["status"],
            }
        return result

    def test_fit(self, req: dict, allocations: list[dict], estimated_cost_usd: float) -> dict:
        """Budget left after the rollout and whether a priced test fits (SPEC §8)."""
        budget = float(req["budget_usd"])
        spent = round(sum(float(a["allocation_usd"]) for a in allocations), 2)
        available = round(budget - spent, 2)
        return {
            "estimated_cost_usd": round(estimated_cost_usd, 2),
            "available_for_test_usd": available,
            "fits_budget": available + 1e-9 >= estimated_cost_usd,
        }

    # --------------------------------------------------------------- creative

    def segments(self, delivery_id: str) -> list[dict]:
        if self._segments is None:
            self._segments = self._table("video_segment_metrics")
        rows = [r for r in self._segments if r["delivery_id"] == delivery_id]
        out = []
        for row in sorted(rows, key=lambda r: r["segment_start_ms"]):
            start, end = row["segment_start_ms"], row["segment_end_ms"]
            out.append(
                {
                    **row,
                    "citation": f"{_mmss(start)}\u2013{_mmss(end)}",
                    "retained_pct": round(row["playbacks_at_end"] / row["playbacks_at_start"] * 100, 1)
                    if row["playbacks_at_start"]
                    else None,
                }
            )
        return out


def latest_per_delivery(rows) -> list[dict]:
    """One row per delivery: the newest visible report replaces earlier snapshots.

    Reports for one delivery are revisions of the same cohort ("Signed review replacing
    the cumulative snapshot"), not additive buckets, so summing them double counts.
    """
    newest: dict[str, dict] = {}
    for row in rows:
        key = row["delivery_id"]
        if key not in newest or row["reported_on"] >= newest[key]["reported_on"]:
            newest[key] = row
    return list(newest.values())


def is_dashboard_export(row: dict) -> bool:
    """Operational dashboard exports are not qualifying-outcome reports."""
    return "dashboard" in (row.get("measurement_definition") or "").lower()


def _mmss(ms: int) -> str:
    return f"{ms // 60000:02d}:{(ms // 1000) % 60:02d}"
