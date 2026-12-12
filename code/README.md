# Campaign planner — setup and usage

Deterministic, standard-library-only agent for the HackerRank Orchestrate
December 2026 challenge ("Are the Campaigns Working?"). No network calls, no
model/API dependency, no credentials.

## Setup

- Python >= 3.10 (standard library only; see `requirements.txt`).
- No installation step. Run everything from the repository root so the
  relative `dataset/` path resolves:

```bash
python3 code/run.py          # writes output.csv, evaluation/evaluation.md,
                             # evaluation/usage_report.md, evaluation/traces.jsonl
python3 code/validate.py     # validates output.csv against the contract (exit 0/1)
python3 code/test_evidence.py  # Phase 1 evidence-layer checks (3,248 assertions)
python3 code/test_planner.py   # planner acceptance tests
python3 code/profile_requests.py  # read-only 500-request inventory (reproduces REQUIREMENTS counts)
```

## Layout

| File | Role |
| --- | --- |
| `code/evidence.py` | Read-only evidence access (`mode=ro`), `as_of` cutoff enforcement, slot/arm metrics. |
| `code/terms.py` | Prose parsers: thresholds, shared caps, signed test slots, worst-case cohorts, placement elements. |
| `code/planner.py` | Per-case plan: classify, evaluate eligible pairs, allocate, compare, recommend, cite, explain. |
| `code/validate.py` | Output-contract validator used by `run.py` and runnable standalone. |
| `code/run.py` | Batch entry point: builds all 500 rows, validates, writes artifacts atomically per run. |
| `code/test_evidence.py`, `code/test_planner.py` | Assert-based test suites (no framework). |
| `code/SPEC.md`, `code/REQUIREMENTS.md`, `code/DECISIONS.md` | Rules, requirements/joins/profile, and the A1–A11 decision docket. |

## Determinism

Same input produces byte-identical `output.csv`: no timestamps, no randomness,
stable sort keys (`case_id` file order, `(ad_id, scope_id)` tie-breaks), and
money rounded to cents at emission. `evaluation/traces.jsonl` records, per
case, the evidence ids actually retrieved and the decision produced; no tool
call is claimed that did not happen.

## Packaging

`code.zip` (submission) contains `code/` plus `evaluation/`; `dataset/` is
never included in the zip.
