"""Run the deterministic planner over the 500 scored requests.

Writes output.csv (repo root), evaluation/usage_report.md (deterministic agent: zero model
calls), and evaluation/traces.jsonl (structured per-case evidence/decision trace), then runs
the evaluator, which owns evaluation/evaluation.md (one verdict per scored case).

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
    # evaluation/evaluation.md is owned by evaluator.py (one PASS/REVIEW/FAIL verdict per case);
    # run.py only writes the machine artifacts so the two schemas cannot overwrite each other.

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
    from evaluator import evaluate  # local import keeps run.py usable standalone
    n_fail, _n_review, _n_pass, _loud = evaluate()
    return 1 if (errors or n_fail) else 0


if __name__ == "__main__":
    raise SystemExit(main())
