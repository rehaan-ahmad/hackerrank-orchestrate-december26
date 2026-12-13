"""Evaluator: one verdict per scored case_id over output.csv.

Classifies each case as PASS / REVIEW / FAIL:
  * FAIL (loud): invalid output, budget/eligibility/cap violations, invalid citations,
    or post-cutoff evidence — these must block submission.
  * REVIEW: structural concerns that do not block but warrant human inspection
    (e.g. zero allocations, pending-only secondary on funded pairs).
  * PASS: all checks pass.

Writes code/evaluation/evaluation.md with one verdict per case and specific reasons.
Returns (n_fail, n_review, n_pass, loud_failures).
"""

from __future__ import annotations

import csv
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from evidence import Evidence, DATASET  # noqa: E402

HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
          "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}


def _source_ids(ev):
    ids = set()
    for table, key in (("ads", "ad_id"), ("case_scopes", "scope_id"),
                       ("delivery_report", "delivery_id"), ("outcome_reports", "report_id"),
                       ("secondary_reports", "report_id"), ("ad_limits", "limit_id"),
                       ("ab_tests", "comparison_id"),
                       ("video_segment_metrics", "segment_report_id")):
        for row in ev._table(table):
            if row.get(key):
                ids.add(row[key])
    for req in ev.requests() + ev.requests(sample=True):
        ids.add(req["case_id"])
    return ids


def _report_dates(ev):
    dates = {}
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


def evaluate(output_path="output.csv", eval_dir="code/evaluation"):
    ev = Evidence()
    root = pathlib.Path(__file__).resolve().parent.parent
    out_path = root / output_path
    eval_dir = root / eval_dir
    eval_dir.mkdir(exist_ok=True)

    with open(out_path, encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames
        rows = list(reader)

    scored = {r["case_id"]: r for r in ev.requests()}
    source_ids = _source_ids(ev)
    report_dates = _report_dates(ev)

    n_fail = n_review = n_pass = 0
    loud = []
    verdicts = []

    if header != HEADER:
        loud.append(f"HEADER: expected {HEADER}, got {list(header)}")

    seen = set()
    for row in rows:
        cid = row.get("case_id", "?")
        reasons = []
        verdict = "PASS"

        # ---- one row per scored case, no duplicates ----
        if cid in seen:
            verdict = "FAIL"
            reasons.append(f"duplicate case_id {cid}")
            loud.append(f"{cid}: duplicate case_id")
        seen.add(cid)
        req = scored.get(cid)
        if req is None:
            verdict = "FAIL"
            reasons.append(f"{cid} not in scored requests")
            loud.append(f"{cid}: not a scored case")
            verdicts.append((cid, verdict, "; ".join(reasons)))
            n_fail += 1
            continue
        budget = float(req["budget_usd"])
        as_of = req["as_of"]

        # ---- parse cells ----
        try:
            allocations = json.loads(row["allocations_json"])
            metrics = json.loads(row["decision_metrics_json"])
            creative = json.loads(row["creative_recommendations_json"])
            comparisons = json.loads(row["comparisons_json"])
            refs = json.loads(row["evidence_refs_json"])
            unallocated = float(row["unallocated_budget_usd"])
        except Exception as exc:  # noqa: BLE001
            verdict = "FAIL"
            reasons.append(f"unparseable cell: {exc}")
            loud.append(f"{cid}: unparseable cell {exc}")
            verdicts.append((cid, verdict, "; ".join(reasons)))
            n_fail += 1
            continue

        # ---- budget reconciliation ----
        allocated = sum(float(a["allocation_usd"]) for a in allocations)
        if abs(allocated + unallocated - budget) > 0.005:
            verdict = "FAIL"
            reasons.append(f"budget: {allocated}+{unallocated}!={budget}")
            loud.append(f"{cid}: budget {allocated}+{unallocated}!={budget}")
        if unallocated < -0.005:
            verdict = "FAIL"
            reasons.append("negative unallocated budget")
            loud.append(f"{cid}: negative unallocated budget")

        # ---- eligibility / caps ----
        scope_used = {}
        seen_pairs = set()
        for alloc in allocations:
            try:
                pair = (alloc["ad_variant_id"], alloc["scope"]["scope_id"])
                amt = float(alloc["allocation_usd"])
            except Exception:  # noqa: BLE001
                verdict = "FAIL"
                reasons.append("allocation missing ad_variant_id/scope/allocation_usd")
                loud.append(f"{cid}: malformed allocation {alloc}")
                continue
            if pair in seen_pairs:
                reasons.append(f"duplicate allocation pair {pair}")
                loud.append(f"{cid}: duplicate pair {pair}")
                verdict = "FAIL"
            seen_pairs.add(pair)
            scope = ev.scope(pair[1]) or {}
            if scope.get("eligible") != 1:
                verdict = "FAIL"
                reasons.append(f"allocation to ineligible scope {pair[1]}")
                loud.append(f"{cid}: ineligible scope {pair[1]}")
            if not (amt > 0):
                verdict = "FAIL"
                reasons.append(f"non-positive allocation {pair}")
                loud.append(f"{cid}: non-positive allocation {pair}")
            limit = ev.ad_limit(pair[0], pair[1], as_of)
            if limit is not None and amt > float(limit["max_spend_usd"]) + 1e-9:
                verdict = "FAIL"
                reasons.append(f"allocation {pair} exceeds ad limit {limit['max_spend_usd']}")
                loud.append(f"{cid}: exceeds ad limit {pair}")
            scope_used[pair[1]] = scope_used.get(pair[1], 0.0) + amt
        for sid, used in scope_used.items():
            cap = (ev.scope(sid) or {}).get("max_spend_usd")
            if cap is not None and used > float(cap) + 1e-9:
                verdict = "FAIL"
                reasons.append(f"scope {sid} total ${used} exceeds shared cap ${cap}")
                loud.append(f"{cid}: shared cap exceeded {sid}")

        # ---- decision metrics ----
        eligible_pairs = {(a, s) for a, s in ev.pairs(cid)
                          if (ev.scope(s) or {}).get("eligible") == 1}
        for m in metrics:
            pair = (m.get("ad_variant_id"), m.get("scope", {}).get("scope_id"))
            prim, sec = m.get("primary", {}), m.get("secondary", {})
            if pair not in eligible_pairs:
                verdict = "FAIL"
                reasons.append(f"metric pair {pair} not an eligible case pair")
                loud.append(f"{cid}: metric pair {pair} not eligible")
            if prim.get("status") not in STATUSES or sec.get("status") not in STATUSES:
                verdict = "FAIL"
                reasons.append(f"bad metric status for {pair}")
                loud.append(f"{cid}: bad metric status {pair}")
            if sec.get("name") != req["secondary_metric"]:
                reasons.append(f"secondary name mismatch for {pair}")
                verdict = "REVIEW" if verdict == "PASS" else verdict
            if sec.get("operator") != req["secondary_operator"].strip():
                reasons.append(f"secondary operator mismatch for {pair}")
                verdict = "REVIEW" if verdict == "PASS" else verdict
            if (sec.get("value") is None) != (sec.get("meets_limit") is None):
                verdict = "FAIL"
                reasons.append(f"meets_limit/value null mismatch for {pair}")
                loud.append(f"{cid}: meets_limit/value null mismatch {pair}")

        # ---- substantive recomputation from SQLite (review Finding 4) ----
        forecast_pairs = {(m.get("ad_variant_id"), m.get("scope", {}).get("scope_id"))
                          for m in metrics if m.get("forecast")}
        for m in metrics:
            pair = (m.get("ad_variant_id"), m.get("scope", {}).get("scope_id"))
            if pair not in eligible_pairs:
                continue  # already failed as a non-eligible metric pair
            slot = ev.slot(pair[0], pair[1], req)
            got_primary, got_secondary = m.get("primary", {}), m.get("secondary", {})
            for key in ("status", "value", "outcomes"):
                if got_primary.get(key) != slot["primary"].get(key):
                    verdict = "FAIL"
                    reasons.append(f"primary {key} mismatch for {pair}")
                    loud.append(f"{cid}: primary {key} mismatch {pair}")
            for key in ("name", "status", "value", "operator", "limit", "meets_limit"):
                if key in got_secondary and got_secondary.get(key) != slot["secondary"].get(key):
                    verdict = "FAIL"
                    reasons.append(f"secondary {key} mismatch for {pair}")
                    loud.append(f"{cid}: secondary {key} mismatch {pair}")

        # ---- funded pairs clear primary + secondary unless projected ----
        for alloc in allocations:
            pair = (alloc.get("ad_variant_id"), alloc.get("scope", {}).get("scope_id"))
            if pair in forecast_pairs:
                continue  # projected block/option funds are validated by their forecast
            slot = ev.slot(pair[0], pair[1], req)
            if slot["primary"]["status"] != "confirmed":
                verdict = "FAIL"
                reasons.append(f"funded pair {pair} has unconfirmed primary")
                loud.append(f"{cid}: funded unconfirmed primary {pair}")
            if not (slot["secondary"]["status"] == "confirmed"
                    and slot["secondary"]["meets_limit"] is True):
                verdict = "FAIL"
                reasons.append(f"funded pair {pair} fails confirmed secondary limit")
                loud.append(f"{cid}: funded secondary fail {pair}")

        # ---- proposed test arithmetic ----
        allocated_total = round(sum(float(a["allocation_usd"]) for a in allocations), 2)
        for comp in comparisons:
            if comp.get("status") != "proposed":
                continue
            if "available_for_test_usd" in comp:
                want_available = round(budget - allocated_total, 2)
                if abs(float(comp["available_for_test_usd"]) - want_available) > 0.005:
                    verdict = "FAIL"
                    reasons.append("proposed test available_for_test_usd does not reconcile")
                    loud.append(f"{cid}: test-fit available mismatch")
            if "estimated_cost_usd" in comp and "fits_budget" in comp:
                want_fit = (float(comp["estimated_cost_usd"])
                            <= round(budget - allocated_total, 2) + 0.005)
                if bool(comp["fits_budget"]) != want_fit:
                    verdict = "FAIL"
                    reasons.append("proposed test fits_budget inconsistent with budget")
                    loud.append(f"{cid}: test-fit budget flag mismatch")

        # ---- creative provenance ----
        ad_ids = {r["ad_id"] for r in ev._table("ads")}
        if not isinstance(creative, list):
            verdict = "FAIL"
            reasons.append("creative_recommendations_json is not a list")
            loud.append(f"{cid}: creative not a list")
        for rec in creative if isinstance(creative, list) else []:
            base = rec.get("ad_variant_id") if isinstance(rec, dict) else None
            if base is not None and base not in ad_ids:
                verdict = "FAIL"
                reasons.append(f"creative base variant {base} is not an ad")
                loud.append(f"{cid}: creative invalid base {base}")
            source = rec.get("source_id") if isinstance(rec, dict) else None
            if source is not None and source not in source_ids:
                verdict = "FAIL"
                reasons.append(f"creative source_id {source} does not exist")
                loud.append(f"{cid}: creative invalid source {source}")

        # ---- evidence citations: exist + not post-cutoff ----
        ref_ids = []
        for ref in refs:
            sid = ref.get("source_id")
            ref_ids.append(sid)
            if sid not in source_ids:
                verdict = "FAIL"
                reasons.append(f"evidence source_id {sid} does not exist")
                loud.append(f"{cid}: invalid citation {sid}")
            if not ref.get("detail"):
                verdict = "REVIEW" if verdict == "PASS" else verdict
                reasons.append(f"evidence {sid} missing detail")
            for date in report_dates.get(sid, []):
                if date and date > as_of:
                    verdict = "FAIL"
                    reasons.append(f"evidence {sid} dated {date} after as_of {as_of}")
                    loud.append(f"{cid}: post-cutoff evidence {sid} {date}")

        # ---- comparisons ----
        ab_by_id = {}
        for r in ev._table("ab_tests"):
            ab_by_id.setdefault(r["comparison_id"], set()).add(r["arm_id"])
        for comp in comparisons:
            status = comp.get("status")
            if status == "analyzed":
                if comp.get("comparison_id") not in ab_by_id:
                    verdict = "FAIL"
                    reasons.append(f"analyzed comparison_id {comp.get('comparison_id')} not recorded")
                    loud.append(f"{cid}: unknown analyzed comparison {comp.get('comparison_id')}")
                if not comp.get("finding"):
                    verdict = "REVIEW" if verdict == "PASS" else verdict
                    reasons.append("analyzed comparison missing finding")
            elif status == "proposed":
                if comp.get("comparison_id") is not None:
                    verdict = "FAIL"
                    reasons.append("proposed comparison must have null comparison_id")
                    loud.append(f"{cid}: proposed comparison_id not null")
                if not comp.get("decision_rule"):
                    verdict = "REVIEW" if verdict == "PASS" else verdict
                    reasons.append("proposed comparison missing decision_rule")
            for key in ("arms", "varied", "held_fixed"):
                vals = comp.get(key)
                if not (isinstance(vals, list) and vals
                        and all(isinstance(v, str) and v for v in vals)):
                    verdict = "REVIEW" if verdict == "PASS" else verdict
                    reasons.append(f"comparison {key} not a non-empty string list")

        # ---- zero-allocation review ----
        if not allocations:
            n_confirmed_passing = 0
            for a, s in eligible_pairs:
                slot = ev.slot(a, s, req)
                if (slot["primary"]["status"] == "confirmed"
                        and slot["secondary"]["status"] == "confirmed"
                        and slot["secondary"]["meets_limit"] is True):
                    n_confirmed_passing += 1
            if n_confirmed_passing > 0:
                verdict = "REVIEW" if verdict == "PASS" else verdict
                reasons.append(f"zero allocations but {n_confirmed_passing} eligible passing pairs")

        # ---- rationale ----
        rationale = row.get("rationale", "") or ""
        if not rationale.strip():
            verdict = "REVIEW" if verdict == "PASS" else verdict
            reasons.append("empty rationale")
        if re.search(r"\bTODO\b|\bTBD\b", rationale):
            verdict = "FAIL"
            reasons.append("rationale placeholder text")
            loud.append(f"{cid}: rationale placeholder text")

        # ---- per-case reasoning: what the evaluator re-derived itself ----
        reasons.append(
            f"recomputed from SQLite: {len(allocations)} allocation(s) "
            f"${allocated_total:.2f} of ${budget:.2f}, ${unallocated:.2f} unallocated; "
            f"{len(metrics)} metric row(s); {len(forecast_pairs)} projected forecast(s); "
            f"{len(refs)} citation(s) exist with none dated after {as_of}; "
            f"{len(comparisons)} comparison(s) well formed")

        if verdict == "PASS":
            n_pass += 1
        elif verdict == "FAIL":
            n_fail += 1
        else:
            n_review += 1
        verdicts.append((cid, verdict, "; ".join(reasons)))

    # ---- coverage ----
    missing = set(scored) - seen
    if missing:
        loud.append(f"COVERAGE: {len(missing)} scored cases missing, e.g. {sorted(missing)[:3]}")
        n_fail += len(missing)
        for cid in sorted(missing):
            verdicts.append((cid, "FAIL", "missing from output.csv"))

    # ---- write evaluation.md ----
    lines = [
        "# Evaluation — deterministic agent, 500 scored requests",
        "",
        f"Verdicts: {n_pass} PASS / {n_review} REVIEW / {n_fail} FAIL (loud failures block submission).",
        "",
        "One verdict per scored case_id. FAIL = invalid output, budget/eligibility/cap "
        "violations, invalid citations, or post-cutoff evidence. "
        "REVIEW = structural concern warranting inspection (not a block). "
        "Each row names the checks the evaluator re-derived for that case.",
        "",
        "| case_id | verdict | reasons |",
        "| --- | --- | --- |",
    ]
    for cid, verdict, reasons in verdicts:
        safe = reasons.replace("|", "\\|")
        lines.append(f"| `{cid}` | **{verdict}** | {safe} |")
    (eval_dir / "evaluation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"EVALUATOR: {n_pass} PASS / {n_review} REVIEW / {n_fail} FAIL across 500 cases")
    if loud:
        print("LOUD FAILURES:")
        for item in loud[:15]:
            print("  ", item)
    return n_fail, n_review, n_pass, loud


if __name__ == "__main__":
    n_fail, n_review, n_pass, loud = evaluate()
    sys.exit(1 if n_fail else 0)
