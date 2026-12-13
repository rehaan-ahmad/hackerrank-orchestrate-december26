"""Validator for output.csv rows against the published contract (code/REQUIREMENTS.md §1).

Contract-required checks follow problem_statement.md + dataset/output_json.md; project checks
(bounds reconciliation, cutoff scan, evidence closure) are labelled in code/DECISIONS.md §3.
Exit code 0 = valid, 1 = violations listed with case_id and field.
"""

from __future__ import annotations

import csv
import json
import math
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
          "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}


def _all_source_ids(ev):
    ids = set()
    for table, key in (("ads", "ad_id"), ("case_scopes", "scope_id"),
                       ("delivery_report", "delivery_id"), ("outcome_reports", "report_id"),
                       ("secondary_reports", "report_id"), ("ad_limits", "limit_id"),
                       ("ab_tests", "comparison_id"), ("video_segment_metrics", "segment_report_id")):
        for row in ev._table(table):
            if row.get(key):
                ids.add(row[key])
    for req in ev.requests() + ev.requests(sample=True):
        ids.add(req["case_id"])
    return ids


def _report_dates(ev):
    """source_id -> list of dates that must be <= the case as_of for the citation to be valid."""
    dates: dict[str, list[str]] = {}
    for row in ev._table("outcome_reports"):
        dates.setdefault(row["report_id"], []).append(row["reported_on"])
    for row in ev._table("secondary_reports"):
        dates.setdefault(row["report_id"], []).append(row["reported_on"])
    for row in ev._table("ad_limits"):
        dates.setdefault(row["limit_id"], []).extend([row["effective_on"], row["reported_on"]])
    for row in ev._table("ab_tests"):
        dates.setdefault(row["comparison_id"], []).append(row["reported_on"])
    for row in ev._table("delivery_report"):
        dates.setdefault(row["delivery_id"], []).append(row["delivery_date"])
    for row in ev._table("video_segment_metrics"):
        if row.get("reported_on"):
            dates.setdefault(row["segment_report_id"], []).append(row["reported_on"])
    return dates


def validate_rows(rows, ev, header=None):
    """rows: list of dicts with string/number cells (as in output.csv). Returns error strings."""
    errors: list[str] = []
    if header is not None and list(header) != HEADER:
        errors.append(f"header: expected {HEADER}, got {list(header)}")
    scored = {r["case_id"]: r for r in ev.requests()}
    if len(rows) != len(scored):
        errors.append(f"row-count: expected {len(scored)}, got {len(rows)}")
    seen_cases = set()
    source_ids = _all_source_ids(ev)
    report_dates = _report_dates(ev)
    ab_by_id: dict[str, set] = {}
    for row in ev._table("ab_tests"):
        ab_by_id.setdefault(row["comparison_id"], set()).add(row["arm_id"])

    for row in rows:
        cid = row.get("case_id", "?")
        tag = f"{cid}:"
        if cid in seen_cases:
            errors.append(f"{tag} duplicate case_id")
        seen_cases.add(cid)
        req = scored.get(cid)
        if req is None:
            errors.append(f"{tag} case_id not in scored requests")
            continue
        budget = float(req["budget_usd"])
        try:
            allocations = json.loads(row["allocations_json"])
            metrics = json.loads(row["decision_metrics_json"])
            creative = json.loads(row["creative_recommendations_json"])
            comparisons = json.loads(row["comparisons_json"])
            refs = json.loads(row["evidence_refs_json"])
            unallocated = float(row["unallocated_budget_usd"])
        except Exception as exc:  # noqa: BLE001 - validator must report, not crash
            errors.append(f"{tag} unparseable cell: {exc}")
            continue
        for name, cell in (("allocations", allocations), ("metrics", metrics),
                           ("creative", creative), ("comparisons", comparisons),
                           ("refs", refs)):
            if not isinstance(cell, list):
                errors.append(f"{tag} {name}_json is not a list")

        case_pairs = set(ev.pairs(cid))
        scope_totals: dict[str, float] = {}
        allocated_total = 0.0
        seen_pairs = set()
        for alloc in allocations:
            try:
                pair = (alloc["ad_variant_id"], alloc["scope"]["scope_id"])
                amount = float(alloc["allocation_usd"])
            except Exception:  # noqa: BLE001
                errors.append(f"{tag} allocation missing ad_variant_id/scope/allocation_usd")
                continue
            if pair in seen_pairs:
                errors.append(f"{tag} duplicate allocation pair {pair}")
            seen_pairs.add(pair)
            if pair not in case_pairs:
                errors.append(f"{tag} allocation pair {pair} not part of case")
            scope = ev.scope(pair[1]) or {}
            if scope.get("eligible") != 1:
                errors.append(f"{tag} allocation to ineligible scope {pair[1]}")
            if not (amount > 0) or math.isnan(amount):
                errors.append(f"{tag} non-positive allocation {pair}")
            limit = ev.ad_limit(pair[0], pair[1], req["as_of"])
            if limit is not None and amount > float(limit["max_spend_usd"]) + 1e-9:
                errors.append(f"{tag} allocation {pair} exceeds ad limit")
            scope_totals[pair[1]] = scope_totals.get(pair[1], 0.0) + amount
            allocated_total += amount
        for scope_id, total in scope_totals.items():
            cap = (ev.scope(scope_id) or {}).get("max_spend_usd")
            if cap is not None and total > float(cap) + 1e-9:
                errors.append(f"{tag} scope {scope_id} total exceeds shared scope cap")
        if abs(allocated_total + unallocated - budget) > 0.005:
            errors.append(f"{tag} allocations+unallocated != budget")
        if unallocated < -0.005:
            errors.append(f"{tag} negative unallocated")

        eligible_pairs = {(a, s) for a, s in case_pairs
                          if (ev.scope(s) or {}).get("eligible") == 1}
        for m in metrics:
            try:
                pair = (m["ad_variant_id"], m["scope"]["scope_id"])
                prim, sec = m["primary"], m["secondary"]
            except Exception:  # noqa: BLE001
                errors.append(f"{tag} decision metric missing pair/primary/secondary")
                continue
            if pair not in eligible_pairs:
                errors.append(f"{tag} metric pair {pair} not an eligible case pair")
            for label, obj in (("primary", prim), ("secondary", sec)):
                if obj.get("status") not in STATUSES:
                    errors.append(f"{tag} {label} bad status for {pair}")
                if obj.get("status") in ("pending", "unavailable") and obj.get("value") is not None:
                    errors.append(f"{tag} {label} null-status carries a value for {pair}")
                if obj.get("status") in ("confirmed", "partial_window", "projected") \
                        and obj.get("value") is None:
                    errors.append(f"{tag} {label} valued status carries null for {pair}")
            if sec.get("name") != req["secondary_metric"]:
                errors.append(f"{tag} secondary name mismatch for {pair}")
            if sec.get("operator") != req["secondary_operator"].strip():
                errors.append(f"{tag} secondary operator mismatch for {pair}")
            if sec.get("limit") is None or abs(float(sec["limit"]) - float(req["secondary_limit_pct"])) > 1e-9:
                errors.append(f"{tag} secondary limit mismatch for {pair}")
            if (sec.get("value") is None) != (sec.get("meets_limit") is None):
                errors.append(f"{tag} meets_limit/value null mismatch for {pair}")

        ref_ids = []
        for ref in refs:
            sid = ref.get("source_id")
            ref_ids.append(sid)
            if sid not in source_ids:
                errors.append(f"{tag} evidence source_id {sid} does not exist")
                continue
            for date in report_dates.get(sid, []):
                if date and date > req["as_of"]:
                    errors.append(f"{tag} evidence {sid} dated {date} after as_of {req['as_of']}")
            if not ref.get("detail"):
                errors.append(f"{tag} evidence {sid} missing detail")
        if len(ref_ids) != len(set(ref_ids)):
            errors.append(f"{tag} duplicate evidence source_id")

        for comp in comparisons:
            status = comp.get("status")
            if status == "analyzed":
                if comp.get("comparison_id") not in ab_by_id:
                    errors.append(f"{tag} analyzed comparison_id not recorded")
                elif set(comp.get("arms", [])) != ab_by_id[comp["comparison_id"]]:
                    errors.append(f"{tag} analyzed arms mismatch for {comp.get('comparison_id')}")
                if not comp.get("finding"):
                    errors.append(f"{tag} analyzed comparison missing finding")
            elif status == "proposed":
                if comp.get("comparison_id") is not None:
                    errors.append(f"{tag} proposed comparison must have null comparison_id")
                if not comp.get("decision_rule"):
                    errors.append(f"{tag} proposed comparison missing decision_rule")
                if len(comp.get("varied", [])) != 1:
                    errors.append(f"{tag} proposed comparison must vary exactly one element")
            else:
                errors.append(f"{tag} comparison bad status {status!r}")
            for key in ("arms", "varied", "held_fixed"):
                vals = comp.get(key)
                if not isinstance(vals, list) or not vals or not all(isinstance(v, str) and v for v in vals):
                    errors.append(f"{tag} comparison {key} must be non-empty string list")

        for rec in creative:
            if not rec.get("element") or not rec.get("proposed_change"):
                errors.append(f"{tag} creative recommendation missing element/proposed_change")
            if rec.get("ad_variant_id") is None and not re.search(
                    r"needs a brief for one new|new still-image ad", req["question"], re.I):
                errors.append(f"{tag} null-base creative without a new-creative request")

        rationale = row.get("rationale", "")
        if not rationale or not rationale.strip():
            errors.append(f"{tag} empty rationale")
        if re.search(r"\bTODO\b|\bTBD\b", rationale):
            errors.append(f"{tag} rationale placeholder text")
    missing = set(scored) - seen_cases
    if missing:
        errors.append(f"coverage: {len(missing)} scored cases missing, e.g. {sorted(missing)[:3]}")
    return errors


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    path = pathlib.Path(argv[0]) if argv else pathlib.Path(__file__).resolve().parent.parent / "output.csv"
    from evidence import Evidence
    ev = Evidence()
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
        header = reader.fieldnames
    errors = validate_rows(rows, ev, header=header)
    for e in errors:
        print(e)
    print(f"{'INVALID' if errors else 'VALID'}: {path} ({len(rows)} rows, {len(errors)} errors)")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
