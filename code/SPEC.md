# SPEC — rules for a plan in “Are the Campaigns Working?”

Status: Phase 0/1 on branch `feat/evidence-layer`. No planner, no `output.csv` generation.
Every rule below was checked against the 37 worked plans in `dataset/sample_output.csv` and the
records they cite. Section 11 is the open-questions list for review.

Conventions: `req` = one row of `marketing_requests.csv`; `as_of` = `req.as_of`;
"visible" = record dated on or before `as_of`; money in USD, rates in percent, 2 decimals max.

---

## 1. What a plan must contain

Output is one row per `case_id` with the 8 columns of `dataset/output.csv` in the published order
(`problem_statement.md` §Required Output; `dataset/output_json.md`). `_json` cells are arrays of
objects, `[]` when empty, `null` for an unreportable value, `0` for a measured zero.

Verified shape counts across the 37 samples: 59 allocation objects (all exactly
`ad_variant_id`, `scope.scope_id`, `allocation_usd`), 270 decision-metric objects, 7 comparison
objects (2 `analyzed`, 5 `proposed`; 2 of the proposed carry the cost block), 7 creative
recommendations, 752 evidence refs (8–27 per case, mean 20.3).

## 2. Candidate universe

- `marketing_requests.case_id` → `case_scopes.case_id` gives the client scopes for the case.
- `case_scopes.scope_id` → `delivery_report.scope_id` gives the deliveries that ran in that scope.
- `delivery_report.ad_id` → `ads.ad_id` gives copy, CTA, media path; `ads.campaign_id` ties the ad to
  the brief in `dataset/campaign_briefs/<client>.md`.
- 45 deliveries sit on scopes with `case_id IS NULL` and `eligible IS NULL`; they belong to peer ads
  and are reachable only through `ads.ad_source`/`campaign_id`, never through the case’s scopes.
  Peer records are benchmark/idea material, not spend targets (§9).

## 3. Cutoff discipline (three separate dates)

Rules that all 37 samples obey:

1. Spend and delivery facts: `delivery_report.delivery_date <= as_of`.
2. Report facts: `reported_on <= as_of` on `outcome_reports` / `secondary_reports`. Later reports
   exist in the files and must be dropped: 54 outcome rows and 71 secondary rows are dated after
   some case’s `as_of` (e.g. `delivery_04`’s settled `secondary-report_05` at 2026-06-08 vs
   `case_01.as_of` 2026-06-05 — the sample uses the pending `secondary-report_04` instead).
3. Spend limits: `ad_limits.effective_on <= as_of` **and** `reported_on <= as_of`. A signed quote
   published on the cutoff but effective later is not yet in force (e.g. `case_62`:
   `ad-limit` row effective 2026-10-11 published 2026-10-07, as_of 2026-10-07 — the row in force is
   the earlier $0 row).

`delivery_date` is never after `as_of` in the data for client scopes; the filter is still applied.

## 4. Primary metric

For a slot `(ad_id, scope_id)` and `req.success_event`:

```
spend    = SUM(delivery_report.spend_usd)                 over visible deliveries
outcomes = SUM(outcome_reports.count)                     stage='outcome', event=req.success_event, visible
cost_per_outcome      = spend / outcomes
max_confirmed_outcomes= outcomes
net_value             = outcomes * req.outcome_value_usd - spend
```

- `req.objective` selects which of the three is `primary.value`; `primary.name` is the field name and
  the unit is `USD` (`cost_per_outcome`, `net_value`) or `count` (`max_confirmed_outcomes`).
- Each delivery carries exactly one distinct `stage='outcome'` event, and it equals
  `req.success_event` for every pair used by a sample (270/270 decision rows).
- Reproduced exactly: all 270 sample decision-metric objects match this calculation on
  `spend_usd`, `qualifying_outcomes`, and the rounded primary value.
- Zero outcomes ⇒ denominator is zero ⇒ status `unavailable`, value `null` (`output_json.md`).
- One slot can hold several visible deliveries; spend and outcomes are summed across them
  (`output_json.md`: “If an arm spans several deliveries … report the combined result”) **after**
  reducing each delivery to its newest visible report. Outcome rows for one delivery are revisions
  (“Signed review replacing the cumulative snapshot”): `delivery_825` carries 228 then 108, so
  `case_54`/ad_41 scores 108, not 336. 114 outcome rows (across 84 scored cases) are revisions visible at cutoff.
- Two outcome rows self-describe as “Operational dashboard export … includes repeated household
  submissions” (`outcome-report_5211`, `_5212`); they are not qualifying-outcome reports and must
  not replace the signed row (`case_323` keeps 13, not 27).

`net_value` variants with no `outcome_value_usd` (16 scored cases, 0 samples):

- 10 cases are full-block reservations. `ad_limits.max_spend_usd` is the reservation price and the
  signed `reason` text carries the per-order contribution, e.g. `ad-limit_737`: “Contribution is
  $9.20 per qualifying order … before the per-order incentive.” The question fixes the arithmetic:
  `projected = floor(price * historical_outcomes_per_ad_dollar)`,
  `net = projected*contribution - projected*incentive_cost_usd - price`, fund only if `net > 0`.
  Cases: 59, 145, 245, 282, 291, 343, 346, 470, 518, 626.
- 6 cases state the contribution in the question text (“…are $22 per qualifying unit for ad_09 and
  $25 for ad_11”, `case_36`). The pair `case_158`/`case_296` states $22 vs $18 for the same ad on the
  same date, so terms must be parsed per case and never cached per campaign.

## 5. Secondary metric and status

```
value = SUM(numerator) / SUM(denominator) * 100     over visible rows with metric = req.secondary_metric
```

- `secondary.name` is copied from `req.secondary_metric` (270/270 samples); metric strings match the
  request exactly, so no name translation table is needed.
- `operator` and `limit` come from `req.secondary_operator` / `secondary_limit_pct`;
  `meets_limit = value <= limit` (for `<=`) or `>=` (for `>=`, 10 scored cases).
- Reports for one delivery are revisions of the same cohort, not additive buckets
  (`secondary-report_2507` 101/120 → `secondary-report_2506` 93/120 on `delivery_961`). Take the
  **newest visible row per (delivery, metric)**, then sum across deliveries.
- Status:
  - `confirmed` — at least one visible row with a non-null numerator. Value from the non-null rows.
  - `pending` — every visible row for that metric has a null numerator (and a populated `settles_on`
    after `as_of`). Value `null`, `meets_limit` `null`. 64/64 sample pending rows follow this, e.g.
    `case_01`/`delivery_04` (`secondary-report_04`, numerator null, settles 2026-06-08).
  A newer pending row therefore hides an older settled row: `case_189`/`delivery_947` has 85/98
  (11-09) then a pending row (11-12), and the request says to defer the ad.
  - `unavailable` — no visible row, or `denominator = 0` (0 such rows exist, but the guide names it).
- The 77 null-numerator secondary rows all settle after the case’s `as_of`; none is overdue.
- No sample uses `partial_window` or `projected`. One visible row is short of its window
  (`secondary-report_04`: 5 elapsed days of a 7-day window) and the sample still calls it `pending`,
  so `partial_window` is not triggered by elapsed < `window_days` alone (§11 A4).
- Worst-case unresolved cohort: when the request fixes a denominator and gives adjudicated and
  unresolved counts (`case_642`/`case_643`: 100 fixed, 98 adjudicated, 2 unresolved, 0/1 observed),
  best = observed/denominator and worst = (observed + unresolved)/denominator. Fund only when the
  worst case meets the limit; report both and the tolerated additions (`2` vs `1`). The pending audit
  row supplies the fixed denominator; the settled 1/101 sibling row is not the audited delivery, and
  the 1/89 row is the ineligible `en-US` scope.

## 6. Allocation constraints

For every funded pair, all 37 samples satisfy:

- `case_scopes.eligible = 1`. No allocation ever lands on a peer or ineligible scope (59/59).
- `allocation_usd <= case_scopes.max_spend_usd` (0 violations) and `<= ad_limits.max_spend_usd` for
  the row in force (0 violations). 50 of the 59 allocations equal `min(scope cap, ad limit)`; the
  other 9 are smaller because the budget ran out (8 cases, e.g. `case_06`) or the rest of a shared
  scope cap was already committed (`case_16`: `ad_69` took $30 of the $75 cap, `ad_70` took the
  remaining $45).
- The scope cap is **shared by every ad funded in that scope**. Evidence: `case_16` funds
  `ad_69/scope_93` $30 (its ad limit) and `ad_70/scope_93` $45; $30+$45 = the $75 scope cap.
  `case_26` funds `ad_120/scope_70` $25 (ad limit) and `ad_117/scope_70` $50, the budget remainder.
- `SUM(allocation_usd) + unallocated_budget_usd = req.budget_usd` in all 37 samples.
  `unallocated_budget_usd` is computed from rollout allocations only — a proposed test’s estimate
  does not reduce it (`problem_statement.md` §When to use an A/B comparison).
- 26 samples leave money unallocated: capped slots ran out (e.g. `case_01` $15) or nothing qualified
  (`case_13` allocates nothing and leaves the full $200).
- A pair is only funded when its secondary is `confirmed` and `meets_limit = true`: 59/59 allocated
  pairs are that; the 96 `confirmed`/`meets_limit=false` and 64 `pending` pairs were never funded.
- Full-block reservations take at most one pair and spend the whole reservation price or nothing
  (`case_59`-style questions say “use at most one and leave the budget unallocated”).

## 7. Ad-limit version selection

`ad_limits` holds 792 rows over 424 `(ad_id, scope_id)` groups; 194 groups have 2–3 rows with
strictly increasing `effective_on`. Rule that reproduces every sample allocation: take the row with
the greatest `(effective_on, reported_on)` among rows visible at §3.3, then use its `max_spend_usd`.

- Superseded and future rows are excluded by the date filter, not by parsing `reason`:
  “Provisional/Preliminary/Earlier …, superseded” rows are the oldest;
  “Next booking proposal / Next-cycle … not approved for the current booking” rows carry a later
  `effective_on` (e.g. `ad-limit_738`, effective 2026-07-25 vs `case_59.as_of` 2026-07-24).
- `reason` is free text and sometimes carries money that is *not* a cap (id 737/739 above). Only
  `max_spend_usd` binds.
- `case_236` is the only group where two rows are visible and neither reads as a draft; max
  `effective_on` resolves it (ad_13 $105 at 06-03 over $130 at 05-31) and matches the sample logic.
- 68 scored groups differ between filtering on `effective_on` and filtering on `reported_on`; §3.3
  uses both so a published-but-not-yet-effective quote cannot raise a cap.

## 8. Comparisons

- `ab_tests.sqlite` maps `comparison_id`→`arm_id`→`delivery_id` with `changed_element`,
  `held_fixed`, `reported_on`. Arm metrics are §4/§5 computed over the arm’s deliveries.
- Each arm is 1 delivery in 182 arms and 2 deliveries in 14 arms (196 arms, 210 rows); `output_json.md` asks for the
  pooled result when pooling is sound (§11 A5).
- Credit a single element only when the comparison isolates it (`problem_statement.md`): the
  `changed_element`/`held_fixed` columns are the evidence. `case_01`/`ab-test_01` isolates
  video-vs-text: arm_01 `delivery_01`/ad_13 $72, 12 outcomes, 3/25 uninstalls (12%);
  arm_02 `delivery_02`/ad_12 $72, 8 outcomes, 1/25 (4%) — matches the sample finding “$6 vs $9,
  12% vs 4%”.
- Proposed test economics (4 samples): `estimated_cost_usd` = both arms plus one-time fees;
  `available_for_test_usd` = `budget_usd - SUM(allocation_usd)`; `fits_budget` = available ≥ cost.
  Verified: `case_636` 2 × $25 = 50 vs 150 − 90 = 60 → true; `case_637` 50 vs 30 → false.
- `fits_deadline` appears only when the request gives a result date; no sample carries it (§11 A3).
  Six scored cases carry the full signed timeline in `ad_limits.reason` (start date, recipients per
  arm, recipients per day, review days, “start date is day zero”): result = start +
  `ceil(recipients / per_day)` delivery days + review days. Verified: `case_50`/`case_88` Jan 28 + 1
  + 2 = Jan 31 (fits), `case_138` Dec 10 + 1 + 2 = Dec 13 (fits), `case_426` Dec 11 + 1 + 2 = Dec 14
  > Dec 13 review (misses), `case_433` accelerated 16/16 = 1 day → Feb 25 (fits, 17 ≥ 16) while
  standard 24/12 = 2 days lands Feb 26; `case_459` accelerated has 13 < 16 available and standard
  misses the date, so no slot fits.
- Proposed test rows carry `comparison_id: null`, short arm names, and a `decision_rule` naming the
  primary and secondary outcome that would switch the plan.

## 9. Creative, video, and peer evidence

- Cite the exact detail: timestamp, image detail, or line of copy (`problem_statement.md` §Match the
  creative to the placement).
- `video_segment_metrics.segment_start_ms/end_ms` are offsets into the linked original video, and
  citations use `mm:ss` with an en dash. Verified: `video-segment_02` = 3000–4000 ms and the sample
  reference is `00:03–00:04` for `ad_13` (media `media/starbucks/scheduled-pickup-…mp4`).
- `playbacks_at_start/end` are cumulative remaining viewers, not per-segment starts:
  `playbacks_at_end(i) == playbacks_at_start(i+1)` holds for all 270 deliveries with segments, and
  `end <= start` always. Retention for a segment is `end/start`; 270 deliveries carry 2–4 contiguous
  segments, 24 of them covering a partial window that does not start at 0 (e.g. 7800–12000 ms), so a
  citation must state the window bounds the request depends on.
- `ad_13`/`delivery_03`: segment 3–4 s holds 84% of arrivals and 36 CTA clicks, the highest click
  count in the video — the basis for the sample’s “open with the phone shot” recommendation.
- Peer ads (`ad_source`/campaign) are benchmarks only when goal, audience, and window are comparable;
  exactly 1 of 45 peer deliveries is cited by any sample (`case_33`, `ad_91`), never funded.

## 10. Evaluation hooks

`evaluation/evaluation.md` needs one verdict per scored `case_id` on evidence, reasoning, decision.
The checks that this spec makes mechanically testable: cutoff filtering (§3), primary/secondary
arithmetic and status (§4–5), eligibility/cap/budget reconciliation (§6), limit-version choice (§7),
comparison arithmetic (§8), and creative citation provenance (§9).

## 11. Open questions for review

| # | Question | Alternatives | Affected | Evidence / recommendation |
| --- | --- | --- | --- | --- |
| A1 | What does a NULL `case_scopes.max_spend_usd` mean? | (a) no scope cap, ad limit + budget bind; (b) scope ineligible; (c) cap = 0 | 80 eligible scopes, 73 scored cases, 0 samples | No sample allocates to a NULL-cap scope. (c) makes `eligible=1` meaningless; (a) is consistent with §6. Checked: `case_38` has one eligible NULL-cap scope, no ad limit, and a $145 budget (budget binds); `case_60` pairs a NULL-cap eligible scope with a capped sibling; `case_63` uses the NULL scope cap but a signed block price as the ad limit. Recommend (a) and state it in the rationale. |
| A2 | Which pairs are “on the booking list”? Questions name ads/bookings in prose and samples fund a subset of eligible pairs. | (a) parse ad ids/quoted names from the question; (b) fund every eligible pair with a qualifying metric | Samples fund 2–3 pairs of 4–8 computed pairs; `case_13` funds none. (b) contradicts `case_01` (ad_13/scope_110 computed, not funded). Recommend (a), planner phase. | |
| A3 | `fits_deadline` day count | (a) `settles_on + window_days` (or the latest arm settles_on) ≤ `decision_deadline`; (b) calendar days from `as_of`; (c) inclusive of the deadline day | 6 scored cases; 0 samples | Resolved by the signed clearance text: result = start + `ceil(required recipients / per day)` full delivery days + review days, start = day zero. Verified against the three stated pairs (Jan 31, Dec 13, Feb 25) and the three misses (Dec 14, Feb 26, no slot). Requests without a stated result date omit the field. |
| A4 | When is `partial_window` legitimate? | (a) only for a non-null value whose report window has not elapsed; (b) any row with elapsed < `window_days` | 1 row: `case_01`/`secondary-report_04`, which the sample calls `pending` | Recommend (a): pending wins when the numerator is null. |
| A5 | Pooling a 2-delivery arm | (a) sum spend and outcomes and the rate counts when `held_fixed` and metric match; (b) report per delivery and refuse to pool | 14 arms, 0 samples | `output_json.md` asks for pooling “when the evidence supports” it. Recommend (a) with an explicit check. |
| A6 | Primary `pending` status | (a) any visible outcome row with null count and no non-null row ⇒ pending; (b) primary is never pending | 62 null-count outcome rows, 0 samples | Consistent with the secondary rule (§5). Recommend (a). |
| A7 | Duplicate outcome/secondary rows for one (delivery, event/metric) | (a) newest visible row per delivery wins, older rows are revisions; (b) sum all rows; (c) prefer `measurement_definition` starting Final/Signed/Reconciled | 114 outcome pairs across 84 scored cases; 5 secondary pairs across 5 cases | The rows are replacements (“Signed review replacing the cumulative snapshot”, identical or re-cut denominators), and `case_13` in the samples is the all-pending variant. Two rows are self-described dashboard exports and are excluded. Recommend (a) plus the dashboard filter; (c) only for delivery_1061, where the two agree once dashboards are dropped. |
| A8 | Reservation projection rounding and eligibility | floor per the question text; verify the “historical outcomes per historical ad dollar” denominator is all visible deliveries of that ad/scope | 10 scored cases, 0 samples | Question text is explicit; no worked plan to confirm. |
| A9 | Agent form (deterministic vs LLM) | (a) fully deterministic evidence+planner; (b) LLM for question parsing only | affects `usage_report.md` token/cost report | The published contract requires a token report either way; a deterministic agent reports 0 calls and says so. Needs a ruling because (b) changes the submission’s cost section. |
| A10 | Are the 37 samples exhaustive exemplars? | — | `partial_window`, `projected`, `unavailable`, `fits_deadline`, zero-denominator, and NULL-cap paths are unexercised | Rules for those come from `output_json.md` and the questions only. |
| A11 | Does “Standard costs $28 total” buy both arms or one? | (a) total for the slot (both arms); (b) per arm | `case_433`/`case_459`, 0 samples | `case_433` has 30 available after the 110 rollout; the total reading fits ($28) and the per-arm reading does not ($56). The wording says “total”, and the same record says “the minimums apply to both arms”. Recommend (a). |

## 12. Verification status

Reproduced by the Phase 1 tests (`code/test_evidence.py`): 270/270 sample decision-metric objects,
37/37 budget reconciliations, 59/59 allocation bounds and eligibility, 64/64 pending secondary rows,
the `case_636`/`case_637` test-cost arithmetic, and the `video-segment_02` timestamp citation.
Not yet exercised by any working code: §11 A1, A2 (funding order), A4–A5, A10–A11 paths, and the
planner itself. Test count: `python3 code/test_evidence.py` executes 3,248 `check()` assertions
across 9 test functions (loops included); the pre-revision-test count was 3,243. See
`code/DECISIONS.md` for the reconciled A1–A11 statuses.
