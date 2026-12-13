"""Run the deterministic planner over the 500 scored requests.

Writes output.csv (repo root), code/evaluation/usage_report.md (deterministic agent: zero model
calls), and code/evaluation/traces.jsonl (structured per-case evidence/decision trace), then runs
the evaluator, which owns code/evaluation/evaluation.md (one verdict per scored case).

Usage: python3 code/run.py
"""

from __future__ import annotations

import csv
import hashlib
import io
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


def render_csv(rows):
    """The exact CSV text written to output.csv (shared with the schema test)."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=HEADER, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def write_outputs(rows, traces, ev):
    errors = validate_rows(rows, ev, header=HEADER)
    with open(ROOT / "output.csv", "w", encoding="utf-8", newline="") as fh:
        fh.write(render_csv(rows))

    eval_dir = ROOT / "code" / "evaluation"
    eval_dir.mkdir(parents=True, exist_ok=True)
    # evaluation/evaluation.md is owned by evaluator.py (one PASS/REVIEW/FAIL verdict per case);
    # run.py only writes the machine artifacts so the two schemas cannot overwrite each other.
    digest = hashlib.sha256((ROOT / "output.csv").read_bytes()).hexdigest()

    (eval_dir / "usage_report.md").write_text(
        "# Token Usage and Cost Analysis — full scored run\n\n"
        "Run: `python3 code/main.py all` over the 500 scored requests in "
        "`dataset/marketing_requests.csv`.\n\n"
        "The planner is a deterministic, standard-library-only program. It calls no model and "
        "no API, so every token and cost total for this run is zero.\n\n"
        "| Provider | Model | Calls | Input tokens | Output tokens | Cost (USD) |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| none | none (deterministic planner) | 0 | 0 | 0 | 0.00 |\n"
        "| **Total** | | **0** | **0** | **0** | **0.00** |\n\n"
        "- Provider: none. No provider is configured, contacted, or required.\n"
        "- Model: none. `code/planner.py` derives each decision from `dataset/*.sqlite` and the "
        "request text; there is no prompt or model configuration file to ship.\n"
        "- Calls: 0 across 500 requests (0.00 calls per request).\n"
        "- Input tokens: 0. Output tokens: 0. Total tokens: 0 (average 0.00 tokens per "
        "request across the 500 scored requests).\n"
        "- Estimated total cost: $0.00. Estimated cost per request: $0.00.\n"
        "- No per-model breakdown is needed: no provider or model is used, and there is no "
        "sampling or nondeterminism to reproduce.\n"
        f"- Reproducibility: rerunning the command reproduces `output.csv` byte for byte "
        f"(sha256 `{digest}`, 500 rows), so no sampling or provider nondeterminism affects "
        "the submission.\n",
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
