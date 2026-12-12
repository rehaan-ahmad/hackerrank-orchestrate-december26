# Decision docket — open questions A1–A11 and acceptance-test audit

Status: for Rehaan's review. No planner code, no `output.csv`, nothing committed.
Sources are cited inline: `PS` = `problem_statement.md`, `OJ` = `dataset/output_json.md`,
`REQ` = a row of `dataset/marketing_requests.csv`, `DB` = a named SQLite row,
`SMP` = a worked plan in `dataset/sample_output.csv`.

## 1. Canonical ID list (A1–A11)

Earlier turns said "A1–A10" because `SPEC.md` §11 then had ten rows. A11 (test-price scope) was
added during the 500-request profiling turn. **The canonical list is A1–A11; IDs are never
renumbered.** The `log.txt` turn-2 entry still says A1–A10 because that was true when written.

| ID | Question | Status |
| --- | --- | --- |
| A1 | NULL `case_scopes.max_spend_usd` semantics | **Still ambiguous** |
| A2 | Candidate-pair selection and funding order | **Still ambiguous** (narrowed; see §2.2) |
| A3 | `fits_deadline` day count | Resolved from contract (signed DB text + stated dates) |
| A4 | `partial_window` trigger | **Still ambiguous** (0 affected scored slots, §2.5) |
| A5 | Pooling multiple deliveries in one arm | **Still ambiguous** (criteria, §2.3) |
| A6 | Primary-metric `pending` status | Resolved from contract (`OJ` status definitions apply to both metrics) |
| A7 | Duplicate-report precedence (incl. dashboard rows) | **Still ambiguous** (partially resolved by row text, §2.4) |
| A8 | Reservation projection rounding / denominator | Resolved from contract (request wording; no residual output difference, §2.6) |
| A9 | Agent form | **Resolved by Rehaan's instruction** — deterministic, no runtime LLM/API (unchanged) |
| A10 | Are the 37 samples exhaustive? | Resolved from contract (samples are development checks, `PS` "Use the sample requests…to develop your checks"; they are disjoint from the scored set) |
| A11 | Test price: per arm or total? | **Still ambiguous** as a global default (per-record wording usually explicit, §2.7) |

## 2. Still-ambiguous rules that can change output

### 2.1 A1 — NULL scope cap (73 scored cases, 80 eligible scopes, 0 samples)

Evidence:

- `case_scopes`: 646 eligible scopes carry a cap; 80 eligible scopes carry `NULL`; all 468
  `eligible=0` scopes and all 45 peer scopes (`case_id IS NULL`, `eligible IS NULL`) carry `NULL`.
  No sample allocates to a NULL-cap scope (verified against `SMP`).
- `PS` Files Provided: client scopes "carry eligibility and spend limits" — NULL is therefore not
  the normal encoding of "ineligible"; the `eligible` column carries that.
- `case_38`: sole eligible scope `scope_329` is NULL-cap, no ad limit exists, budget $145.
  `case_63`: NULL-cap eligible scope, but signed block ad limits ($131/$62) bind.
  `case_60`: NULL-cap eligible scope beside a capped ($150) eligible sibling.

Competing interpretations and output difference:

- (a) NULL = no scope cap; ad limit and budget bind → `case_38` can fund up to $145.
- (b) NULL = unusable scope → `case_38` funds $0 of its only eligible scope.
- (c) NULL = cap 0 → same as (b), and makes `eligible=1` meaningless.

**Recommendation: (a).** It is the only reading consistent with `eligible=1` plus an explicit
`eligible=0` column, and with `evidence.py:allocation_bound`, which already ignores NULL bounds.
State it in the rationale when a NULL-cap scope is funded. Affects up to 73 scored cases; material
only where a NULL-cap pair is the best passing pair.

### 2.2 A2 — Candidate pairs and funding order (all 500 cases for funding; metrics resolved)

What the samples actually prove (verified by running `evidence.py` over the 37 samples):

- **Metrics universe is resolved:** all 270 sample `decision_metrics_json` objects are exactly the
  eligible (`eligible=1`) pairs of their cases — 270/270, 0 on ineligible scopes, 0 omitted.
  `OJ` says report metrics "for each ad and placement that affects your decision"; the samples'
  practice is *every eligible pair*.
- **Funding subset/order is sample-resolved for the base path:** fund only pairs with confirmed
  primary and `meets_limit=true`; rank `cost_per_outcome` ascending, `net_value` descending
  **per observed spend dollar**, `max_confirmed_outcomes` descending; cap each at
  `min(ad limit, scope cap remaining, budget remaining)`; tie-break `(ad_id, scope_id)`. This
  reproduces **37/37 sample allocation sets and amounts exactly**. Ranking `net_value` by raw
  value instead reproduces only 36/37 — it fails `case_12`, whose question says "net contribution
  per dollar of observed ad spend" (want ad_53/scope_101 $75 then scope_46 $50; raw-value greedy
  gives $89/$36). Per-dollar and per-outcome `net_value` rankings are indistinguishable on the
  samples (both 37/37) and produce identical greedy allocations on all 52 scored `net_value`
  cases (verified), so that sub-choice has no output effect.

What remains ambiguous — prose narrowing in scored families, where a question restricts the
fundable set beyond `eligible=1` (e.g. audited-rate floors, "approved language", placement-review
named ads, reservation at-most-one, worst-case Spanish variant). These are explicit in the text
case-by-case; there is no sample exercising most of them.

**Recommendation:** metrics = every eligible pair (sample rule). Funding = base greedy rule above,
after applying only restrictions the question states explicitly (recorded per case in the
rationale). Do **not** parse ad ids out of prose as the candidate gate — only 46/500 scored
questions name an ad id, while samples report all eligible pairs regardless.

### 2.3 A5 — Pooling multiple deliveries in an arm (14 arms, 0 samples)

Evidence:

- `OJ`: "If an arm spans several deliveries, identify the deliveries and report the combined
  result when the evidence supports pooling them." `PS`: "Give a specific element credit only
  when the comparison isolates it."
- 196 arms total; 14 have 2 deliveries (all `arm_02`). They split by `assignment_method` text:
  - Clean preassigned second batches (pool): `ab-test_412/107/457/449/565/355` — "independent
    post-flight roster reconciliation… disjoint subjects… distinct eligible keys across the entire
    experiment"; `ab-test_638/639` — randomized share, "assigned treatment has multiple deliveries".
  - Contaminated refills (do not pool for credit): `ab-test_52/219/596/541` — "Refill delivery…
    Scope recorded separately from the main panel" (in `ab-test_52` additionally "supplemental
    store-code batch… repeat shoppers… No cross-list receipt or shopper key has been signed off").
  - Mixed: `ab-test_161` — roster "passed deduplication and no replacements joined it", but
    seven returns were added for block 2 (removed from the retained count); `ab-test_58` —
    "publisher check for both treatment batches is still open at the booking cutoff".

Output difference: pooled vs main-delivery-only arm spend/outcomes/secondary for these 14
comparisons, and whether an element-credit claim is made.

**Recommendation:** pool only the clean preassigned/randomized batches (identify all deliveries);
for refills, report the main delivery as the credited arm and list the refill separately; for
`ab-test_161` pool but note the removed returns; for `ab-test_58` report pooled arithmetic with
the publisher check recorded as pending and no element credit.

### 2.4 A7 + A6 — Settlement and duplicate precedence (84 outcome cases, 5 secondary cases, 61 primary-pending cases)

Primary `pending` (A6) is resolved from contract: `OJ` defines `pending` = "the result is still
expected" for the status field given for *both* metrics. 62 visible null-count outcome rows
(61 scored cases) therefore read `pending` with null value; they are never funded.

Duplicate precedence (A7) remains formally ambiguous where row text is silent, but the data is
largely self-describing:

- Replacement language: `delivery_825` 228 (null definition) → 108 "Signed review replacing the
  cumulative snapshot…" (`case_54`); `delivery_837` 88 → 48 (same text, `case_63`);
  `delivery_820` null "Qualification review still open" → 20 "Final unique qualifying outcomes
  after reconciliation" (`case_43`).
- Secondary revision flipping the limit: `delivery_961` 101/120 → 93/120; `case_209` reads 77.5%
  and fails its ≥80% limit under newest-wins, passes (80.8%) under summing.
- Two rows self-describe as non-evidence: `outcome-report_5211/_5212` "Operational dashboard
  export… Includes repeated household submissions" — exclude (`case_323` keeps the signed 13, not 27).
- Counts at scored cutoffs: 114 outcome (delivery,event) pairs across 84 cases have >1 visible
  row, **all** with differing values; 5 secondary pairs across 5 cases, all differing.

Output difference: (a) newest-visible-per-delivery vs (b) sum-all changes primary values and
secondary `meets_limit` in up to 89 cases (e.g. `case_54` 108 vs 336 outcomes; `case_209`
pass→fail). (c) "prefer Final/Signed text over date" only ever differs on `delivery_1061`, where
the dashboard filter already removes the conflicting row.

**Recommendation: (a) newest visible row per (delivery, metric), dashboard exports excluded.**
This is already implemented in `evidence.py` (`latest_per_delivery`, `is_dashboard_export`) and
keeps all 270 sample metrics exact.

### 2.5 A4 — `partial_window` trigger (0 affected scored slots)

`OJ` defines `partial_window` only as "the value covers part of the measurement window". The one
sample row short of its window (`case_01` `secondary-report_04`, 5 of 7 days elapsed) is labelled
`pending` because its numerator is null. Verified over scored eligible slots: **zero** confirmed
secondary slots have a newest visible row with elapsed days (either `reported_on − delivery_date`
or `as_of − delivery_date`) below `window_days`, and zero have `settles_on > as_of` with a
non-null numerator.

**Recommendation:** emit `partial_window` only when a value exists but its window has not elapsed
— a branch that fires zero times on this dataset — otherwise `confirmed`/`pending`/`unavailable`
per §2.4. No output difference either way today; flagged so the planner does not invent values.

### 2.6 A8 — Reservation rounding (resolved; listed because SPEC §11 carried it as open)

The 10 reservation questions state the arithmetic explicitly ("round the projected count down to
a whole outcome"; "project…by multiplying its reservation price by historical outcomes per
historical ad dollar"). Verified: in all 10, reservation price = `ad_limits.max_spend_usd` =
case budget, and every candidate slot has exactly **one** visible delivery — so "that same
delivery" vs "all slot deliveries" cannot change any number. Floor, at-most-one, positive-net-only
(`case_470`: −35.25/−44.00 → fund nothing) are the rules. No decision needed.

### 2.7 A11 — Test price scope: per arm or total (2 directly affected cases; rule affects 20 priced cases)

Evidence:

- `OJ`: "include `estimated_cost_usd` for both arms and any fees"; `PS`: "add the cost of both
  arms and any one-time fees."
- Sample `case_636`: "$25 of media for each arm" → sample `estimated_cost_usd = 50` (= 2 × 25).
  Per-arm phrasing therefore sums both arms. `case_637` confirms `fits_budget` arithmetic.
- Scored question phrasings: 14× "at least $X of media per arm"; 6× one-time setup fee in the
  question (plus more in signed clearances).
- Signed clearances (DB `ad_limits.reason`): `case_50/88` "media floor is $22 for each arm and
  the experiment readout setup is $6 once"; `case_138/426` "Media is $23 per arm with no setup
  charge"; `case_433/459` "**Standard costs $28 total**… Accelerated costs $22 total… the
  minimums apply to both arms."

Output difference: only `case_433`/`case_459` turn on the word "total". Total reading:
`estimated_cost_usd` 28/22, fits the $30 available in `case_433`. Per-arm reading: 56/44,
`fits_budget=false` in both. Every other priced case states "per arm"/"for each arm" or "once"
explicitly, so a *global* default is the wrong tool.

**Recommendation:** parse the scope token per source record — "per arm/for each arm" ×2, "total"
×1, "once" fee ×1 — and ask Rehaan to confirm the "total" reading for `case_433`/`case_459`
since no sample exercises it. Flagged still-ambiguous only for those two records.

## 3. Acceptance-test audit (REQUIREMENTS.md §6, tests 1–37)

Labels: **[C]** contract-required (published contract or output guide), **[S]** sample-derived
(worked plans), **[P]** project-optional (our own quality/process bar), **[Q]** question/DB-derived
expectation for named cases. Unsupported hard thresholds are marked **[X]** and corrected in
`REQUIREMENTS.md`.

| # | Verdict | Basis |
| --- | --- | --- |
| 1 header | [C] | `dataset/output.csv` header + `PS` §Required Output table |
| 2 500 rows/coverage | [C] | `PS`: "one plan per row in marketing_requests.csv" |
| 3 JSON shape/keys | [C] shape; [P] no-NaN (JSON validity) | `OJ` per-column schemas |
| 4 budget reconciliation | [C] substance; [P] ±0.005 tolerance | `PS` `unallocated_budget_usd` = budget left after allocations; samples exact |
| 5 allocation bounds | [C/S] | eligibility + spend limits (`PS` Files Provided; evaluator "respect eligibility…limits"); samples 59/59. NULL-cap half depends on A1 |
| 6 no `eligible=0` funding | [C/S] | same as 5 (duplicate emphasis, keep) |
| 7 secondary fields/status | [C/S] | `OJ` status + `meets_limit` definitions; request fields are the source values |
| 8 evidence refs | [C] resolve+detail; **[X] "≥3 per case" removed**; [P] closure/no-duplicate | `OJ` evidence refs; no contract minimum count (samples happen to be 8–27). Revised: ≥1 ref supporting each claim-bearing object (project rule) |
| 9 comparisons ids/rules | [C] | `OJ` analyzed/proposed rules verbatim |
| 10 creative recs | [C] element/change/reference; **[X] "null only for case_275" as a universal rule removed** | `OJ` allows null ad for "a new idea with no base variant" anywhere. Revised: null only when the request asks for new creative with no base (only `case_275` qualifies on current reading) |
| 11 rationale | [C] topic (goal/budget/limit); **[X] 80–600 chars removed**; [P] placeholder ban | `PS` rationale definition has no length. Samples are 127–256 chars — a description, not a rule |
| 12 revision values | [P/Q] | DB row texts (§2.4); already asserted in `test_evidence.py` |
| 13 pending semantics | [C/S] | `OJ` pending definition + sample `case_01` |
| 14 post-cutoff exclusion | [C] | `PS`: "evidence available by `as_of`"; evaluator checks cutoff. (60 = sample slots in the existing test, not scored slots) |
| 15 no future-dated record used | [C] | same as 14 |
| 16 samples reproduced | [S] | `PS`: samples are to develop checks; project gate, not a scored-output contract term |
| 17 sample zero-allocation cases | [S] | worked plans |
| 18–19 shared-cap newest | [Q] | 18 requests state both caps; newest-bind follows the publication logic of `ad_limits` |
| 20–23 reservation/threshold outcomes | [Q] | explicit question arithmetic (§2.6); threshold floor never binds a funded pair in data |
| 24–25 fits_deadline slots | [C] conditional presence; [Q] values | `OJ`: `fits_deadline` only when request gives a deadline; values from signed DB formula (A3) |
| 26 sample test fit | [S] | `case_636/637` worked plans |
| 27 sample comparison | [C/S] | `OJ` format + sample |
| 28 contaminated A/B | [C] principle; [P] pooling call | `PS` isolate-credit rule; `assignment_method` texts (§2.3) |
| 29 brief cases | [P/Q] | question wording (`case_275` brief; `case_570` "without commissioning a new asset") — expectation, not contract |
| 30 language scopes | [C] | eligibility + `PS` language-comparison instruction |
| 31 placement approval | [Q] | question text per case family |
| 32 `case_189` deferral | [Q] | question: "If the latest audit is pending, defer that ad" |
| 33 worst-case cohort | [Q] | `case_642/643` question arithmetic |
| 34 byte-identical reruns | [P] | determinism is our design claim, not a contract term |
| 35 shuffle-invariance | [P] | process guarantee |
| 36 no case branches in planner | [P] | anti-hardcoding process rule from earlier instructions |
| 37 validator behavior | [P] | our tooling check |

Net effect of the audit: tests 8, 10, 11 lose their unsupported hard thresholds (the substance —
supported claims, sourced references, a real rationale — stays). Everything else is either
contract/sample law or an explicitly labelled project/q-derived expectation.

## 4. Test command and what "3,248 checks" counts

Command (from repo root): `python3 code/test_evidence.py` → exit 0, prints
`OK — 3248 checks passed`.

- `CHECKS` is incremented once per `check()` call (the file's only `assert` lives inside
  `check()`). There are **9 test functions** (`test_decision_metrics`, `test_allocations`,
  `test_pending_semantics`, `test_revisions_and_dashboards`, `test_ad_limit_selection`,
  `test_stated_terms`, `test_comparison_and_test_fit`, `test_video_citation`,
  `test_cutoff_excludes_future_reports`) plus one plan-count check in `main()`. Those 10 are the
  independent test cases; 3,248 is the number of *executed assertions*, inflated by loops
  (≈270 decision objects × ~8 assertions, 59 allocations, and the playback-chain loop over all
  segment deliveries).
- The earlier "3,243 checks" predates `test_revisions_and_dashboards` (5 assertions: 108, 77.5,
  `meets_limit=false`, 13, dashboard-row count) — 3243 + 5 = 3248. Two assertions in
  `test_comparison_and_test_fit` (pooled-arm spend/flag) are conditional on the first pooled arm
  belonging to a sample case; it belongs to scored `case_412`, so they do not execute.
- `SPEC.md` §12 is corrected to say 3,248 executed assertions across 9 test functions.

## 5. Decisions requested from Rehaan

1. **A1:** confirm NULL eligible scope cap = no scope cap (ad limit + budget bind).
2. **A2:** confirm metrics = all eligible pairs; funding = confirmed+passing only, ranked as in
   §2.2, with explicit prose restrictions applied per family.
3. **A5:** confirm the pooling split in §2.3 (clean batches pooled; refills listed, not credited).
4. **A7:** confirm newest-visible-per-delivery with dashboard exclusion (already implemented).
5. **A11:** confirm "$28 total" buys both arms in `case_433`/`case_459`.
6. **Audit edits:** confirm removal of the ≥3-refs, rationale-length, and null-only hard thresholds.

A3, A6, A8, A9, A10 need no ruling (resolved above). A4 needs none (zero affected slots).
