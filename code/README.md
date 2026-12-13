# Campaign planner — setup and usage

Deterministic, standard-library-only agent for the HackerRank Orchestrate
December 2026 challenge ("Are the Campaigns Working?"). No network calls, no
model/API dependency, no credentials, no model cost. The same inputs produce
the same `output.csv` byte for byte, so the submitted file is always the
program's own output.

## Setup and reproduction

- Python >= 3.10 (standard library only; see `requirements.txt`).
- No installation step. Run everything from the repository root so the
  relative `dataset/` path resolves.

```bash
python3 code/main.py all      # tests, then the scored run, then the evaluator
```

That single command is the one to reproduce the submission. Narrower modes:

```bash
python3 code/main.py test       # acceptance suite only
python3 code/main.py run        # planner only: output.csv + evaluation artifacts
python3 code/main.py eval       # evaluator on the current output.csv
python3 code/main.py validate   # contract validator on the current output.csv
```

Individual checks, all runnable standalone:

```bash
python3 code/test_suite.py             # 14,308 assertions across 8 areas
python3 code/test_evidence.py          # evidence layer, 3,248 assertions
python3 code/test_planner.py           # planner acceptance, 2,046 assertions
python3 code/test_review_regressions.py  # review findings F1-F7, 420 assertions
python3 code/validate.py               # contract check on output.csv (exit 0/1)
python3 code/profile_requests.py       # read-only 500-request inventory
```

`main.py` exits non-zero when the validator or the evaluator reports a failure,
so a broken run cannot pass as green.

## Layout

| File | Role |
| --- | --- |
| `code/evidence.py` | Read-only evidence access (`mode=ro`), `as_of` cutoff enforcement, slot/arm metrics, refill and revision filtering. |
| `code/terms.py` | Prose parsers: thresholds, shared caps, signed test slots, worst-case cohorts, fixed booking options, placement clearance, family classification. |
| `code/planner.py` | Per-case plan: classify, evaluate eligible pairs, allocate, compare, recommend, cite, explain. |
| `code/evaluator.py` | Independent review of `output.csv`: recomputes metrics from SQLite and writes one verdict per case. |
| `code/validate.py` | Output-contract validator used by `run.py` and runnable standalone. |
| `code/run.py` | Batch entry point: builds all 500 rows, validates, writes artifacts. |
| `code/main.py` | CLI that chains tests, run, evaluator, and validator. |
| `code/test_*.py` | Assert-based suites (no framework). |
| `code/SPEC.md`, `code/REQUIREMENTS.md`, `code/DECISIONS.md` | Rules, requirements/joins/profile, and the A1–A11 decision docket. |

## How comparison results are used

- Every `ab_tests` row is read at the `as_of` cutoff; rows reported later, and
  refill deliveries that sit outside the assigned panel, are excluded from arm
  totals. Arms are linked to deliveries by `delivery_id`, never by ad or date.
- An analyzed comparison reports both-arm spend, qualifying outcomes, cost per
  outcome, settled secondary rate and pending rows. A single changed element is
  credited only when the test isolated it; otherwise the rationale says the
  comparison cannot separate the change from its confounds.
- A proposed test varies exactly one element, states the fixed factors, prices
  both arms plus placement fees against the budget left after rollout, and sets
  `fits_deadline` only from a stated result date and signed timing. When it does
  not fit, the decision rule names the binding constraint (budget or deadline)
  rather than guessing.

## How the evaluator reviews decisions

`code/evaluator.py` re-derives each verdict from the dataset instead of trusting
the row:

- recomputes primary and secondary metrics per pair and compares them to the
  emitted `decision_metrics_json`;
- checks that every funded pair has a confirmed primary and a settled secondary
  that meets the client's operator and limit, unless it is a projected
  block/option purchase carrying its own forecast;
- checks budget reconciliation, eligible ads/scopes, caps, referenced ids, and
  that no citation is dated after the cutoff;
- checks proposed-test arithmetic (`available_for_test_usd`, `fits_budget`) and
  creative provenance (`ad_variant_id`, `source_id`).

Verdicts are PASS, REVIEW (structural observation worth a human look), or FAIL
(loud, blocks submission). `code/evaluation/evaluation.md` holds one reasoned
verdict per scored case; `code/evaluation/usage_report.md` records the full-run
provider/model/call/token/cost totals (zeros for the deterministic path);
`code/evaluation/traces.jsonl` holds the scored per-case traces.

## Prompts and configuration

There are none: no model is called, so the package ships no prompt files, no
API keys, and no runtime configuration. `requirements.txt` records the only
dependency, the Python standard library.

## Known ceilings

- Placement clearance is enforced from the request/clearance text (required CTA,
  video-only, single image, language, edition/cover) plus `_MEDIA_ATTRIBUTES` in
  `code/terms.py` (inspected attributes for `dataset/media/` assets: shoe colour,
  device finish, drink presentation, video style, and storefront address). Arbitrary
  unseen media assets would require a vision/OCR pass at ingest to populate that table.
- Rotation/flighting of an ad across several deliveries is treated as the same
  creative; the planner does not re-key evidence per rotation.

## Determinism and packaging

Same input produces byte-identical `output.csv`: no timestamps, no randomness,
stable sort keys (`case_id` file order, `(ad_id, scope_id)` tie-breaks), and
money rounded to cents at emission. `code/evaluation/traces.jsonl` records, per
case, the evidence ids actually retrieved and the decision produced; no tool call
is claimed that did not happen.

`code.zip` contains this `code/` directory at its root, including
`code/evaluation/` with both reports and the scored traces. `dataset/` is never
included in the zip: place the kickoff `dataset/` next to `code/` after
extracting, then run `python3 code/main.py all` from that root.
