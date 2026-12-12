"""Run the deterministic planner over the 500 scored requests.

Writes output.csv (repo root), evaluation/evaluation.md (one verdict per scored case),
evaluation/usage_report.md (deterministic agent: zero model calls), and
evaluation/traces.jsonl (structured per-case evidence/decision trace).

Usage: python3 code/run.py
"""

from __future__ import annotations

import csv
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from evidence import Evidence
from planner import Planner
from validate import HEADER, validate_rows

ROOT = pathlib.Path(__file__).resolve().parent.parent


def build(ev):
    planner = Planner(ev)
    rows, traces = [], []
    for req in ev.requests():
        row, trace = planner.plan(req)
        rows.append(row)
        traces.append(trace)
    return rows, traces


def write_outputs(rows, traces, ev):
    errors = validate_rows(rows, ev, header=HEADER)
    with open(ROOT / "output.csv", "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=HEADER, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    eval_dir = ROOT / "evaluation"
    eval_dir.mkdir(exist_ok=True)
    by_case_errors: dict[str, list[str]] = {}
    for e in errors:
        by_case_errors.setdefault(e.split(":")[0], []).append(e)
    lines = [
        "# Evaluation — deterministic agent, 500 scored requests",
        "",
        "One verdict per scored case_id. Evidence = records retrieved at the as_of cutoff; "
        "Reasoning = metrics/comparisons derived from those records; Decision = eligibility, "
        "caps, budget, and secondary-limit compliance (validator: code/validate.py).",
        "",
    ]
    trace_by_case = {t["case_id"]: t for t in traces}
    for row in rows:
        cid = row["case_id"]
        trace = trace_by_case[cid]
        case_errors = by_case_errors.get(cid, [])
        verdict = "FAIL" if case_errors else "PASS"
        refs = len(json.loads(row["evidence_refs_json"]))
        allocs = json.loads(row["allocations_json"])
        lines.append(
            f"- `{cid}` ({trace['family']}): **{verdict}**. Evidence: {refs} cited records, "
            f"{len(trace['evidence_retrieved']['pairs_evaluated'])} eligible pairs evaluated at "
            f"cutoff. Decision: {len(allocs)} allocation(s), "
            f"${row['unallocated_budget_usd']} unallocated. Rules: "
            f"{', '.join(trace['rules_applied'])}."
            + (f" Errors: {'; '.join(case_errors)}" if case_errors else ""))
    (eval_dir / "evaluation.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    (eval_dir / "usage_report.md").write_text(
        "# Token Usage and Cost Analysis\n\n"
        "This submission was produced by a fully deterministic, standard-library-only program "
        "(`code/run.py`). It made **0 model calls**, used **0 input tokens** and **0 output "
        "tokens**, and incurred **$0.00** total cost ($0.00 per request across 500 requests). "
        "No API keys, credentials, or network calls were used.\n",
        encoding="utf-8")
    with open(eval_dir / "traces.jsonl", "w", encoding="utf-8") as fh:
        for trace in traces:
            fh.write(json.dumps(trace, separators=(",", ":"), ensure_ascii=False) + "\n")
    return errors


def main():
    ev = Evidence()
    rows, traces = build(ev)
    errors = write_outputs(rows, traces, ev)
    families: dict[str, int] = {}
    for t in traces:
        families[t["family"]] = families.get(t["family"], 0) + 1
    total_alloc = sum(len(json.loads(r["allocations_json"])) for r in rows)
    print(f"wrote {ROOT / 'output.csv'}: {len(rows)} rows, {total_alloc} allocations")
    print("families:", dict(sorted(families.items())))
    print(f"validator errors: {len(errors)}")
    for e in errors[:20]:
        print(" ", e)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
