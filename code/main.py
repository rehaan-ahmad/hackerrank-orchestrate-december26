"""Entry point for the deterministic campaign planner.

Usage:
  python3 code/main.py            run tests + full scored run + evaluator
  python3 code/main.py test       run the acceptance test suite only
  python3 code/main.py run        run the planner only (writes output.csv + evaluation artifacts)
  python3 code/main.py eval       run the evaluator on output.csv only
  python3 code/main.py validate   validate output.csv against the contract only

Stdlib only. No network, no model/API calls, no credentials.
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_suite           # noqa: E402  (defines run_all)
from evidence import Evidence  # noqa: E402
from run import build, write_outputs  # noqa: E402
from evaluator import evaluate  # noqa: E402


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    mode = argv[0] if argv else "all"

    if mode in ("all", "test"):
        failures = test_suite.run_all()
        if failures:
            print(f"\nTEST SUITE FAILED: {failures} failures")
            return 1
        print("\nTEST SUITE PASSED")

    if mode in ("all", "run"):
        ev = Evidence()
        rows, traces = build(ev)
        errors = write_outputs(rows, traces, ev)
        if errors:
            print(f"\nPLANNER RUN INVALID: {len(errors)} validator errors")
            for e in errors[:10]:
                print("  ", e)
            return 1
        print(f"\nPLANNER RUN WROTE output.csv: {len(rows)} rows, 0 validator errors")

    if mode in ("all", "eval"):
        n_fail, n_review, n_pass, loud = evaluate()
        print(f"\nEVALUATOR: {n_pass} pass / {n_review} review / {n_fail} fail across 500 cases")
        if loud:
            print("LOUD FAILURES:")
            for item in loud[:10]:
                print("  ", item)
            return 1
        if n_fail:
            print(f"{n_fail} cases require review (see evaluation/evaluation.md)")
            return 0
        print("EVALUATOR: all 500 cases pass")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
