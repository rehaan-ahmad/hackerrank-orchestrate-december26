# Requirements, joins, request profile, and Phase 2 plan

Status: pre-implementation. Companion to `code/SPEC.md`; nothing here changes the dataset or the
worked samples. The corpus counts, family tables, and concern counts below are produced by
`python3 code/profile_requests.py` (read-only, stdlib only); the §4 rules cite the rows they were
derived from.

Corpus facts that shape the whole design:

- 500 scored requests, 500 unique `case_id`, 30 campaigns (16–20 requests each).
- 37 worked samples. **The two case sets are disjoint** (intersection empty;
  `case_636`/`case_637` are sample-only), so samples validate arithmetic and output shape, never a
  scored answer. All 500 scored rows need a plan from rules.
- 221 ads, 1,239 case-scope rows (344 cases have one eligible scope, 154 have two, 2 have three,
  none has zero), 2,155 deliveries, 4,571 outcome rows, 2,193 secondary rows, 792 ad-limit rows,
  210 A/B rows over 98 comparisons, 594 video segments.
- Objectives: `cost_per_outcome` 418, `net_value` 52, `max_confirmed_outcomes` 30.
- Secondary operators: `<=` 490, `>=` 10. Budgets $120–$215. `as_of` 2026-01-13 … 2026-12-20.
  Deadlines are `as_of` + 2 days (98), +3 (290), +4 (112).

## 1. Output contract matrix

`output.csv` has exactly these columns, in this order. One row per scored `case_id`.

| Column | Schema | Validation (must hold for every row) |
| --- | --- | --- |
| `case_id` | string `case_\d+` | In the scored set; unique; 500 rows total. |
| `allocations_json` | array of `{ad_variant_id, scope:{scope_id}, allocation_usd}` | `(ad, scope)` is a pair of this case; scope `eligible=1`; `allocation_usd > 0`; no duplicate pair; each value ≤ ad limit, ≤ scope cap when non-null, ≤ `min(allocation bound, budget remaining)`; `SUM + unallocated = budget_usd` (±0.005). Empty array allowed only when no eligible pair has a confirmed primary and a passing/pending secondary that the family permits. |
| `unallocated_budget_usd` | number ≥ 0 | Equals `budget_usd − SUM(allocations_usd)`; `0` when fully committed (including a $0 budget, sample `case_34`). |
| `decision_metrics_json` | array of `{ad_variant_id, scope:{scope_id}, primary{name,value,unit,status}, secondary{name,value,unit,status,operator,limit,meets_limit}}` | One object per pair that affects the decision. `primary.name == request.objective`; `secondary.name == request.secondary_metric`; `secondary.operator == request.secondary_operator`; `secondary.limit == request.secondary_limit_pct`; units `USD`/`count`/`percent`; status in `confirmed,pending,unavailable,partial_window,projected`; `value` is `null` exactly for `pending`/`unavailable`; `meets_limit` is a boolean whenever a value exists (`confirmed`/`partial_window`/`projected`) and `null` otherwise. `spend_usd` and `qualifying_outcomes` accompany `cost_per_outcome`; numerator/denominator included when the rate is the claim. |
| `creative_recommendations_json` | array of `{ad_variant_id, element, proposed_change, reference}` | `element` and `proposed_change` non-empty. `ad_variant_id` is a real ad of the case, or `null` only for a new idea. `reference` is present whenever the recommendation leans on a timestamp, image detail, or copy line, and that source appears in `evidence_refs_json`. |
| `comparisons_json` | array of analyzed or proposed objects | Analyzed: `status="analyzed"`, `comparison_id` and `arms` exist in `ab_tests` for this case, `varied`/`held_fixed` non-empty string lists, `finding` reports both arms' primary and secondary (and pending results), with spend/outcomes or rate counts when checking. Proposed: `status="proposed"`, `comparison_id=null`, short arm names, exactly one `varied` element, non-empty `held_fixed`, non-empty `decision_rule`; `estimated_cost_usd`, `available_for_test_usd`, `fits_budget` when prices are given; `fits_deadline` only when a result date is given. |
| `evidence_refs_json` | array of `{source_id, detail}` | `source_id` exists and belongs to the case's evidence closure (request, brief, scope, ad, delivery, outcome/secondary report, ad-limit, A/B, video segment); `detail` non-empty and specific; no duplicate `(source_id, detail)`; at least one ref supports each claim-bearing object (project rule — the contract sets no minimum count; samples happen to carry 8–27). |
| `rationale` | string | Non-empty and brief (contract); names the objective, the budget outcome, and the secondary-limit outcome; explains a zero allocation and any pending exclusion; contains no numeric claim absent from the metrics or refs. No length bounds — the contract sets none (samples run 127–256 chars). |

Contract tolerances: extra keys are allowed where `output_json.md` invites them ("Add forecasts,
uncertainty bounds, or test feasibility fields when the request calls for them"), so the reservation
family may carry a `forecast` object and the test family `fits_deadline`. Unknown extra keys are
ignored by the validator, malformed required keys are not.

## 2. Input → join → cutoff map

Every read is filtered to records dated on or before `marketing_requests.as_of`. `NULL` dates are
treated as invisible until a non-null date exists.

| Source | Join | Supplies | Cutoff / selection rule |
| --- | --- | --- | --- |
| `marketing_requests.csv` | `case_id` | campaign, question, `as_of`, deadline, budget, objective, success event, unit value, incentive, secondary metric/operator/limit | The row itself; `as_of` is the cutoff for everything else. |
| `campaign_briefs/*.md` | `campaign_id` in the brief header | goal, primary metric, qualifying outcome, total budget, testing allowance, promotion close | No dated rows; used for goal/allowance language, never to override a request field. |
| `case_scopes.sqlite` | `case_id` → `scope_id` | country, region, audience, platform, channel, language, age band, `eligible`, `max_spend_usd` | Report every scope; fund only `eligible=1`. `NULL` cap = no scope cap (A1). |
| `delivery_report.sqlite` | `scope_id` + `ad_id` → `delivery_id` | delivery date, spend | `delivery_date <= as_of`; slot aggregates all visible deliveries of an ad in a scope. |
| `outcome_reports.sqlite` | `delivery_id`, `stage='outcome'`, `event = success_event` | qualifying count | `reported_on <= as_of`; newest visible row per delivery replaces older snapshots; drop "Operational dashboard export" rows; null count = pending. |
| `secondary_reports.sqlite` | `delivery_id`, `metric = secondary_metric` | numerator/denominator | `reported_on <= as_of`; newest visible row per delivery; null numerator = pending; zero denominator = unavailable. |
| `ad_limits.sqlite` | `ad_id` + `scope_id` | ad-level spend cap, reservation price/contribution | `effective_on <= as_of` and `reported_on <= as_of`; latest `(effective_on, reported_on)` wins. |
| `ab_tests.sqlite` | `delivery_id` → comparison/arm | changed element, held fixed, assignment method | `reported_on <= as_of`; arms pooled only over deliveries whose `held_fixed` and metric agree. |
| `ads.sqlite` | `ad_id` | campaign, source (campaign/peer), media path, copy | Media path must exist under `dataset/` (0 missing); peer ads are benchmarks, never funded. |
| `video_segment_metrics.sqlite` | `delivery_id` | segment start/end ms, playbacks, clicks | Inherits the delivery's cutoff; cite `mm:ss` with an en dash and state the window bounds. |

Join closure per case: request → scopes → deliveries → outcome/secondary reports; request → ads;
ad + scope → limits; delivery → A/B arms; delivery → video segments; campaign → brief.

## 3. Request profile — 500 scored cases

### 3.1 Question families (first match wins; order is the precedence table)

| Family | Cases | Objectives (cpo/net/max) | Example |
| --- | ---: | --- | --- |
| `worst_case_cohort` | 2 | 2 / 0 / 0 | `case_642` |
| `reservation_math` | 26 | 0 / 16 / 10 | `case_59` |
| `threshold_commit` | 40 | 34 / 4 / 2 | `case_43` |
| `shared_cap_split` | 34 | 34 / 0 / 0 | `case_82` |
| `ab_review` | 22 | 16 / 4 / 2 | `case_58` |
| `placement_review` | 20 | 14 / 4 / 2 | `case_61` |
| `benchmark_peer` | 57 | 51 / 4 / 2 | `case_68` |
| `brief_review` | 6 | 6 / 0 / 0 | `case_216` |
| `reconciliation` | 14 | 8 / 4 / 2 | `case_52` |
| `rollout_plus_test` | 40 | 40 / 0 / 0 | `case_71` |
| `creative_revision` | 22 | 22 / 0 / 0 | `case_55` |
| `creative_selection` | 100 | 88 / 8 / 4 | `case_37` |
| `generic_fund` | 117 | 103 / 8 / 6 | `case_49` |

Residual bucket: empty. `generic_fund` (117) is the explained residual — a plain "where should the
next spend go / which additional spend" ask with no side instruction; 44 open with "Where would the
next spend be backed by the most efficient qualified delivery…". It uses the same rank-and-allocate
path as `creative_selection` minus the creative citation. Multi-label depth: 117 cases match one
family, 299 two, 80 three, 4 four.

Feature mix by family (cases with at least one …):

| Family | NULL eligible cap | ineligible scope row | pending report | video ad |
| --- | ---: | ---: | ---: | ---: |
| worst_case_cohort | 0 | 2 | 2 | 2 |
| reservation_math | 6 | 20 | 0 | 14 |
| threshold_commit | 10 | 0 | 20 | 18 |
| shared_cap_split | 14 | 0 | 0 | 18 |
| ab_review | 0 | 22 | 10 | 14 |
| placement_review | 0 | 20 | 0 | 6 |
| benchmark_peer | 0 | 57 | 0 | 28 |
| brief_review | 0 | 6 | 0 | 5 |
| reconciliation | 4 | 14 | 0 | 6 |
| rollout_plus_test | 0 | 26 | 0 | 18 |
| creative_revision | 10 | 22 | 10 | 10 |
| creative_selection | 14 | 66 | 0 | 42 |
| generic_fund | 15 | 77 | 1 | 55 |

The decoy ineligible scope is universal in six families (ab_review, placement_review, benchmark_peer,
brief_review, reconciliation, creative_revision) and present in four more, which makes "never
allocate to `eligible=0`" a dataset-wide test rather than a spot check.

### 3.2 Exceptional instructions (counts over 500)

| Instruction | Cases | Rule source |
| --- | ---: | --- |
| "Use `delivery_N` as the reference extract" | 57 | question text; 40 campaign ads, 17 peer ads |
| "Require at least N confirmed outcomes before funding an unproven option" | 40 | question text; threshold per case |
| Shared cap published twice (old/new) | 18 | question text; newest ≤ `as_of` binds |
| "Reservations are full-budget alternatives", project outcomes, floor, at most one | 10 | question text + `ad_limits.reason` |
| Signed contribution stated per ad in the question | 6 | question text (`case_36/44/158/296/532/569`) |
| Cohort-zero test rule | 20 | question text |
| Placement-approval element that must stay visible | 20 | question text |
| Per-arm media floor ± one-time setup | 14 | question text (6 more carry the same terms inside a signed clearance) |
| Signed test timeline (start, recipients, per-day, review days) | 6 | `ad_limits.reason` (`case_50/88/138/426/433/459`) |
| Best/worst-case unresolved cohort | 2 | question text (`case_642/643`) |
| Draft creative awaiting approval | 34 | question text |
| "Keep the currently approved … fixed" | 30 | question text |
| Audited-rate floor (role/audience audit) | 10 | question text |
| Engagement target from a peer brand | 19 | question text; all inside `benchmark_peer` |
| Language restriction (approved language / Telugu / English–Spanish arms) | 6 | question text |
| New creative brief for a new ad | 1 | question text (`case_275`); 4 more reconcile an existing brief (`case_216/456/268/627`), and `case_570` explicitly forbids commissioning a new asset |

### 3.3 Concern coverage (task checklist, cases matching at least one phrase)

| Concern | Cases | Contract surface | Example |
| --- | ---: | --- | --- |
| pending vs settled | 44 | `decision_metrics.status`, refs | `case_54` |
| publication dates | 51 | refs, cutoff filter | `case_36` |
| markets, audiences, languages, placements | 99 | allocation scope, `held_fixed` | `case_50` |
| ineligible scopes | 10 by text; **332 by data** | funding filter, rationale | `case_76` |
| ad-specific and shared caps | 28 by text; 248 by data | allocation bounds | `case_54` |
| budget alternatives | 26 | empty/one allocation | `case_52` |
| signed contribution and incentive terms | 22 | primary `net_value`, forecast | `case_36` |
| confirmed-outcome thresholds | 40 | rationale, `decision_rule` | `case_43` |
| partial or unresolved cohorts | 57 | status vocabulary | `case_52` |
| best/worst-case calculations | 2 | rationale (+ forecast/`range` keys) | `case_642` |
| creative approval and asset restrictions | 87 | creative `element`/`change` | `case_61` |
| benchmark comparability | 57 | `held_fixed`, reference | `case_68` |
| test prices, setup fees, review dates | 58 | comparison cost/fit keys | `case_50` |
| new creative brief | 6 by text; **1 true new ad** | creative rec with null base | `case_275` |

No request asks for a two-point sensitivity table; the nearest asks are the two true best/worst cases
(`case_642`/`case_643`, below), the 2 return-risk follow-ups (`case_161`, `case_449`), the 10
reservation "cancellation/returns ceiling" cases, and the 40 confirmed-outcome floors — all
expressible as a conservative rule plus a rationale sentence.

## 4. Resolutions found while profiling (new since SPEC v1)

These are deterministic and testable; they are recorded here because the planner depends on them.

1. **Signed test timing (6 cases).** The signed clearance text gives a start date, required unique
   recipients per arm, recipients assigned per day, and review days, and says: result date = start +
   full delivery days + full review days, start is day zero. With `delivery_days = ceil(required /
   per_day)`:
   - `case_50`/`case_88`: Jan 28 + 1 + 2 = **Jan 31**, the stated date → fits.
   - `case_138`: Dec 10 + 1 + 2 = **Dec 13** → fits. `case_426`: clearance begins Dec 11 → **Dec 14**
     > Dec 13 review → does not fit.
   - `case_433`: standard 24/12 = 2 days → Feb 26 (miss); accelerated 16/16 = 1 day → **Feb 25**
     (fits, 17 available ≥ 16) → accelerated is the largest feasible slot.
   - `case_459`: accelerated has only 13 available < 16 → infeasible; standard fits inventory but
     lands Feb 26 > Feb 25 → no slot fits, explain the inventory/timing change.
2. **Shared-cap versions (18 cases).** Every case states an older, higher cap and a newer, lower
   one; all newer statements are dated ≤ `as_of`; no "is" statement is future-dated. The newest
   "published and effective on … is" cap binds. In all 18 the older cap is strictly higher, so
   using it over-allocates and is detectable.
3. **Stated contribution is per case, not per ad.** The same ad gets different terms in different
   requests: `ad_123` is $22 in `case_158` and $18 in `case_296`; `ad_09` is $22 in `case_36` and
   $18 in `case_532`. The winner flips in each pair (36→`ad_09`, 532→`ad_11`; 44→`ad_50`,
   569→`ad_51`; 158→`ad_123`, 296→`ad_124`). A cache keyed by ad id alone would be wrong.
4. **Reservation with no positive net.** `case_470` projects −$35.25 and −$44.00 → zero allocation,
   `unallocated = 135`. `case_59` projects $46.65 vs $26.00 → `ad_101`, full $135.
5. **Revision precedence.** 114 outcome rows across 84 scored cases are revisions visible at
   cutoff; 5 secondary pairs across 5 cases are too. Newest visible row per delivery wins; the two dashboard exports are excluded
   (`case_323` keeps 13, not 27). Verified in `code/test_evidence.py`.
6. **A/B contamination is explicit.** `ab-test_52`'s `assignment_method` says the supplemental batch
   was invited from an open list, contains repeat shoppers, and has no cross-list key signed off —
   the prose tells the planner those deliveries cannot be credited as a clean arm. Only 3 A/B rows
   carry this marker set, so a keyword rule plus a conservative fallback is enough.
7. **Worst-case unresolved cohort (2 cases).** `case_642`/`case_643` give a fixed 100-checkout
   cohort, 98 adjudicated, 2 unresolved, at most one added misroute each, denominator fixed at 100,
   and 0 vs 1 observed misroutes. Best case = observed/100 (0%, 1%), worst case = (observed + 2)/100
   (2%, 3%), against a 2% limit; tolerated additional misroutes = 2 vs 1. `case_642` passes on the
   worst case and can fund; `case_643` fails (3% > 2%) and must hold. The pending Spanish audit row
   (`secondary-report_2494`/`_2497`, denominator 100) is the record to cite. The settled 1/101 row on
   the sibling ad in the same eligible scope is not the audited delivery, and the 1/89 row sits in the
   ineligible `en-US` scope.
8. **A brief mention can be a prohibition.** `case_570` asks to fill a placement *without*
   commissioning a new asset; a keyword rule that treats every "brief/asset" mention as a new-ad ask
   would emit a wrong null-base recommendation.

## 5. Phase 2 implementation plan

Deterministic, stdlib only, no runtime LLM/API. New files:

| File | Responsibility |
| --- | --- |
| `code/terms.py` | Parse prose terms into typed records: shared-cap statements, signed test timeline, thresholds, stated contribution, reservation block price, language restriction, contamination markers. One regex per known template; unknown template → `None`, never a guess. |
| `code/planner.py` | Per-case pipeline: load → classify family → candidate pairs → slot metrics → eligibility/limit/cap → allocate → comparison → creative → refs → rationale → record. |
| `code/validate.py` | The §1 matrix as executable checks over the produced CSV; exits non-zero with the offending `case_id` and field. |
| `code/run.py` | Build all 500 rows, validate, write `output.csv` atomically, print family/allocation/ref summaries. |
| `code/test_planner.py` | §6 acceptance tests, assert-based, no framework. |

Pipeline inside `planner.py`:

1. **Classify** with the §3.1 precedence table. Store the family on the plan for the evaluator.
2. **Candidates**: `ev.pairs(case_id)` filtered to `eligible=1` scopes and deliveries visible at
   `as_of`. Exclude ads outside the requested market/placement when the question names one.
3. **Metrics**: `ev.slot()` for spend/primary/secondary. For `net_value` with an empty
   `outcome_value_usd`, resolve contribution in this order: request text terms → `ad_limits.reason`
   reservation terms → no value (`unavailable`). Never infer a value from another case.
4. **Fund**: keep pairs whose primary is `confirmed` and whose secondary is `confirmed` and
   `meets_limit`. A pending secondary is excluded, matching `case_01` (the Seattle text ad with the
   Jun 8 uninstall report is held while the Seattle video is funded). Allocate greedily by objective
   (`cost_per_outcome` asc, `net_value` desc, `max_confirmed_outcomes` desc), bounded by
   `min(scope cap left, ad limit, budget left)`. `NULL` scope cap = no scope bound. Stop at zero.
5. **Family overlays**, in this order:
   - `worst_case_cohort`: use the pending audit row's fixed denominator plus the prose observed and
     unresolved counts; best = observed/denominator, worst = (observed + unresolved)/denominator;
     fund only if the worst case meets the limit; report both and the tolerated additions.
   - `shared_cap_split`: cap the pair set's total at the newest stated shared cap.
   - `threshold_commit`: drop candidates below the stated confirmed-outcome floor; name the floor.
   - `reservation_math`: project `floor(price / spend × outcomes)`, net =
     `projected × (contribution − incentive) − price`; pick at most one positive; else leave all
     unallocated; emit a `forecast` object.
   - `rollout_plus_test`: fund rollout pairs first, then compute test cost (per-arm media × 2 + fees,
     or the signed slot total) against `budget − allocations`, and the result date when the signed
     timeline gives one; `fits_deadline` only with a stated date.
   - `benchmark_peer`: compare the reference/peer delivery only when goal, audience, and window are
     comparable; otherwise say it is not a benchmark and do not copy its rate.
   - `ab_review` / `reconciliation`: analyze the recorded comparison; pool 2-delivery arms only when
     `held_fixed` and metric agree; exclude contaminated assignment batches; report pending arms.
   - `placement_review`: fund the named existing ad and keep the approval-required elements visible.
   - `brief_review`: reconcile the served cut with the existing brief unless the question explicitly
     asks for a new ad; only `case_275` gets a null-base recommendation, and `case_570`'s
     "without commissioning a new asset" suppresses it.
   - `creative_revision`: recommend a follow-up test only when the current cohort's settled count is
     zero; otherwise state what the test supports and what stays fixed.
   - `creative_selection` / `generic_fund`: add a creative recommendation only when the question asks
     for a creative claim or a new/edited asset; otherwise `[]`.
6. **Refs**: one ref per record actually used (scope, delivery, newest outcome/secondary row,
   binding ad-limit, brief, A/B, segment), with a claim-specific `detail`.
7. **Rationale**: deterministic sentence assembly from the chosen family, the funded/held decision,
   the cap arithmetic, and the secondary result.

Determinism: no timestamps, no randomness, stable sort keys (`case_id`, `ad_id`, `scope_id`), money
rounded to 2 decimals at the boundary. Same input → byte-identical CSV.

Deliverables alongside the run: `evaluation/evaluation.md` with one verdict per scored case
(evidence/reasoning/decision, generated from validator results plus family checks) and
`evaluation/usage_report.md` stating 0 model calls, 0 tokens, $0 (deterministic agent), per the
contract's token-report requirement.

Open decisions still needed from Rehaan (SPEC §11): A1 NULL cap (recommend "no scope cap"), A2 pair
selection from prose (recommend ad ids/quoted placements, else all eligible pairs), A3 now resolved
for the 6 signed-timeline cases and omitted elsewhere, A4 `partial_window`, A5 pooling, A6 primary
pending, A7 revisions (recommend newest + dashboard filter), A8 reservation rounding (question text
is explicit), A9 deterministic form (recommend yes; affects `usage_report.md`), A10 unexercised
statuses, A11 whether "costs $28 total" buys both arms in `case_433`/`case_459` (recommend total, as
written; the alternative makes `case_433` unaffordable at 30 available).

## 6. Acceptance tests (exact)

All are assert-based and run against the real dataset; tests 12–15 reuse checks already passing in
`code/test_evidence.py`. Values are the current expected results.

**Contract and coverage**

1. `header == [case_id, allocations_json, unallocated_budget_usd, decision_metrics_json, creative_recommendations_json, comparisons_json, evidence_refs_json, rationale]`.
2. 500 rows; `case_id` set equals `marketing_requests.csv`; no duplicates; no sample-only id.
3. Every `_json` cell parses as a list; every object has its required keys; no `NaN`/`Infinity`.
4. For all 500: `abs(sum(allocations_usd) + unallocated_budget_usd − budget_usd) <= 0.005`.
5. Every allocation `(ad, scope)` belongs to the case's pairs; scope `eligible == 1`; `0 < amount <= min(ad limit, scope cap if not null, budget)`.
6. No allocation targets an `eligible=0` scope (332 cases contain one).
7. `decision_metrics` secondary name/operator/limit equal the request fields for all 500; status vocabulary is the allowed set; `meets_limit` is null exactly when the value is null.
8. [C/P] Every `evidence_refs.source_id` resolves in the loaded sources and belongs to the case's closure; no duplicate `(source_id, detail)`; ≥1 ref supports each claim-bearing object. (No minimum ref count — see `code/DECISIONS.md` §3.)
9. Every `comparisons` analyzed id exists in `ab_tests` for that case and its arms match; every proposed object has `comparison_id=null` and a non-empty `decision_rule`.
10. [C] Every creative recommendation has non-empty `element`/`proposed_change`; when `reference` is a timestamp or copy line, the source appears in `evidence_refs_json`. [P/Q] `ad_variant_id=null` only for a new-creative request with no base variant (on current reading: `case_275` only; `case_570` forbids a new asset).
11. [C] Rationale non-empty and covers goal, budget outcome, and secondary-limit outcome for all 500. [P] No placeholder text (`TODO`, `TBD`, `n/a`). (No length bounds — see `code/DECISIONS.md` §3.)

**Cutoff and revisions**

12. `case_54`/`ad_41`/`scope_336` outcome = 108 (not 336); `case_209` secondary = 77.5 and `meets_limit=false`; `case_323` = 13 (dashboard 27 excluded).
13. Sample `case_01`/`secondary-report_04` is `pending`, not `partial_window` or `confirmed`.
14. 60 slots have post-cutoff secondary rows; none of those rows appears in any metric or ref.
15. No `reported_on`/`delivery_date`/`effective_on` after `as_of` is used anywhere; a scan of every ref id proves it.

**Allocation arithmetic**

16. Samples: 270/270 decision-metric objects, 59/59 allocations, 37/37 budgets reproduced.
17. Sample `case_13`: 0 allocations and `unallocated=200`; sample `case_34`: 0 allocations and `unallocated=0` (budget 0).
18. `case_82`: total allocation ≤ 110 (newest cap), strictly < 133 (old cap).
19. For all 18 shared-cap cases: total ≤ newest stated cap; where the old cap is higher, total is strictly below it.
20. `case_59`: allocation `{ad_101, scope_340, 135}`, unallocated 0; `case_145`: `{ad_92, scope_389, 125}`, unallocated 0.
21. `case_470`: 0 allocations, `unallocated=135` (both projections negative).
22. Stated-term flips: `case_36→ad_09`, `case_532→ad_11`; `case_44→ad_50`, `case_569→ad_51`; `case_158→ad_123`, `case_296→ad_124`.
23. Threshold cases (40): no funded pair has `qualifying_outcomes < N`; rationale names N.

**Family behaviour**

24. `case_50`/`case_88`: `fits_deadline=true`, result 2026-01-31; `case_138`: true, 2026-12-13; `case_426`: false, result 2026-12-14 vs review 2026-12-13.
25. `case_433`: proposed accelerated slot, `estimated_cost_usd=28`, result 2026-02-25, available 30, `fits_budget=true`; `case_459`: no proposed test is reported feasible, and the rationale names 13 < 16 accelerated inventory plus the Feb 26 standard result date.
26. Sample `case_636`/`case_637`: test cost 50, available 60/30, `fits_budget` true/false.
27. Sample `case_01`: analyzed `ab-test_01` (video 12% vs text 4%) plus proposed Seattle test.
28. `case_52`/`ab-test_52`: contaminated supplemental deliveries are not pooled into a clean arm claim; the plan states what can be credited and proposes a clean comparison.
29. `case_275`: creative recommendation with `ad_variant_id=null`, a named element, and a brief/asset ref; `case_216/456/268/627`: recommendation targets the existing ad and reconciles the served cut with the brief; `case_570`: **no** null-base recommendation (question says "without commissioning a new asset").
30. `case_640`/`case_641`: only the eligible `te-IN` scope is funded or cited (the `en-IN` sibling is ineligible); `case_642`/`case_643`: the Spanish `es-US` audit is analysed and the `en-US` scope is never funded.
31. `case_61`/`case_64` (placement review): funded ad keeps the approval-required element visible, and the rationale cites the placement record.
32. `case_189`: the newer pending secondary row defers the ad; the plan does not fund it on the older settled value.
33. `case_642`: best 0%, worst 2%, tolerated additions 2 → worst case meets the 2% limit and the Spanish variant is funded; `case_643`: best 1%, worst 3%, tolerated 1 → hold with 0 allocation and state 3% > 2%.

**Process guarantees**

34. Two consecutive runs produce byte-identical `output.csv` (SHA-256 equal).
35. Shuffling the input request order produces the same rows (order-independent).
36. `grep -n "case_[0-9]" code/planner.py` returns no executable case-specific branch; only the documented rule tables and tests may name cases.
37. `code/validate.py` exits 0 on the produced CSV and 1 with a field-specific message on a mutated copy (drop a key, push an allocation over a cap, set `meets_limit` on a pending row).
