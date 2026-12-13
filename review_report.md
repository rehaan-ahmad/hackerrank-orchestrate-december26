# Independent Review Report — HackerRank Orchestrate December 2026

## 1. Repository & Worktree Status (Pre-Review)

- **Branch**: `feat/evidence-layer` at commit `8cc87f8` (`ahead 1` of `origin/feat/evidence-layer`; `main` at `44cc3a7`).
- **Working tree**: Clean (`nothing to commit, working tree clean`; no concurrent uncommitted changes observed).
- **Additional worktree**: `/home/rehaan-ahmad/.local/share/kilo/worktree-pool/hackerrank-orchestrate-december2-8bc56d1ffe1f/lean-trillium` at `44cc3a7` (detached HEAD).
- **`BUILD_PROMPTS.md`**: Not present in the repository root.
- **Repository edits during review**: None (`git status --short` empty).

---

## 2. Verification Summary (Tests, 500-Row Output Contract, 37 Worked Samples)

### Non-Destructive Checks Executed
- `python3 code/main.py test` ([test_suite.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/test_suite.py)): exited `0` (`TOTAL CHECKS: 14288`, `FAILURES: 0`, `TEST SUITE PASSED`).
- `python3 code/test_evidence.py` ([test_evidence.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/test_evidence.py)): exited `0` (`OK — 3248 checks passed`).
- `python3 code/test_planner.py` ([test_planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/test_planner.py)): exited `0` (`OK — 2046 checks passed`).
- `python3 code/main.py validate` ([validate.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/validate.py)): exited `0` (`VALID: output.csv (500 rows, 0 errors)`).
- [evaluator.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/evaluator.py) was audited by inspection rather than executed directly because `evaluate()` overwrites [evaluation.md](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/evaluation/evaluation.md).

### 500-Row Output Contract & Raw SQLite Metric Verification
- Verified [output.csv](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/output.csv): valid UTF-8, LF line endings only (no `\r`), exact 8-column header (`case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale`), and 500 unique `case_id` rows matching [marketing_requests.csv](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/marketing_requests.csv).
- Independently recomputed `decision_metrics_json` from raw SQLite tables ([case_scopes.sqlite](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/case_scopes.sqlite), [delivery_report.sqlite](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/delivery_report.sqlite), [outcome_reports.sqlite](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/outcome_reports.sqlite), [secondary_reports.sqlite](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/secondary_reports.sqlite)) across all 500 scored requests: **0 mismatches** on eligible pairs, primary status/values, and secondary status/values (note: `net_value` reservation cases without `outcome_value_usd` report `primary.status="unavailable"` and carry projected net in `forecast`, whereas the 10 `max_confirmed_outcomes` block-reservation cases omit `forecast` entirely).

### 37 Worked Sample Agreement
- **Allocations, unallocated budgets, and decision metrics**: `37/37` match [sample_output.csv](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/sample_output.csv).
- **Comparisons and creative recommendations**: **8/37 samples differ** from [sample_output.csv](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/sample_output.csv):
  - `case_01`, `case_32`: Proposed test copies the *completed* test's `varied` and `held_fixed` text (e.g., Boston video-vs-text into Seattle opening-scene test; confounded flavor+composition into cup-count test), and `case_32` emits `[]` for `creative_recommendations_json`.
  - `case_30`, `case_33`, `case_34`, `case_636`, `case_637`: `creative_recommendations_json` is `[]` instead of the worked plan's recommendation (`ad_137`, `ad_102`, `ad_85`, `ad_13` segment `00:04–00:07.8`, `ad_139`).
  - `case_11`: Classified as `brief_review` and emits a spurious canned `creative_recommendations_json` entry where `sample_output.csv` has `[]`.

---

## 3. Substantive Findings

### Finding 1 (CRITICAL) — 10 full-block `max_confirmed_outcomes` reservations allocate `$0` (`allocations_json = []`)
- **Files / Lines**: [terms.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/terms.py#L15), [evidence.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/evidence.py#L267-L281), [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L130-L154), [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L446-L469)
- **Affected Cases**: `case_54`, `case_63`, `case_197`, `case_247`, `case_307`, `case_308`, `case_440`, `case_477`, `case_520`, `case_586`.
- **Source Evidence**:
  - `terms.classify_family` matches `"one complete block"` into `reservation_math`.
  - In these 10 `max_confirmed_outcomes` cases, `ad_limits.max_spend_usd` gives the fixed block price (e.g., `case_54`: `ad-limit_713` `$150` on `ad_41`, `ad-limit_715` `$71` on `ad_42`) and `ad_limits.reason` states `"Signed indivisible booking for the next flight: ..."` with no `"Contribution is $..."` clause.
  - `_reservation_candidates()` calls `ev.reservation_terms()`, which requires `_CONTRIBUTION` regex, returns `None`, skips all candidates, and returns `[]` — leaving the entire budget unallocated.
  - [evaluation.md](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/evaluation/evaluation.md) flagged all 10 as `REVIEW` (`zero allocations but 2 eligible passing pairs`), but [main.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/main.py#L57-L59) still exited `0`.
- **Expected Behavior**: For indivisible block reservations with `objective == "max_confirmed_outcomes"`, project `floor(price_usd / spend_usd * qualifying_outcomes)` for each secondary-passing block with `price_usd <= budget_usd`, record `forecast`, and fund the single block with the highest projected outcomes (e.g., `case_54`: `ad_41/scope_336` at `$150` -> `11` projected vs `ad_42` at `$71` -> `7`).
- **Proposed Regression Test** (`code/test_review_regressions.py`): `test_block_reservation_max_outcomes()`.

### Finding 2 (CRITICAL) — Creative, media, CTA, copy-language, and playback-window eligibility gates ignored
- **Files / Lines**: [evidence.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/evidence.py#L133-L154), [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L90-L128), [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L425-L505)
- **Affected Cases**: 51 creative/media/CTA/window-gated cases across `marketing_requests.csv`.
- **Source Evidence**: `Planner` only reads `ad_limits.max_spend_usd` and never evaluates creative eligibility constraints in `ad_limits.reason`, `question`, `ads` (`ad_copy`, `cta`, `media_path`), `dataset/media/`, or `video_segment_metrics`:
  - **Wrong store address in image (`case_639`)**: [nashik-scooping-parlour-1931441694681199.jpg](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/amul/nashik-scooping-parlour-1931441694681199.jpg) visibly displays `PLOT NO.-29, GUTTA NO-170, MAHAVEER NAGAR CIDCO WALUJ MAHANAGAR , SAMBHAJINAGAR, MAHARASHTRA-431136` at the bottom (not Panchvati, Nashik). `case_639` states the storefront image must run in full (`No alternate artwork, crop, or text-only version is approved`), so neither ad qualifies (`[]`, `$150` unallocated), yet [output.csv](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/output.csv) funded `ad_188` `$150`. (`case_638` clears the top-76% crop, yet omits the crop from `creative_recommendations_json`.)
  - **Excluded product card (`case_513`)**: `ad_limits.reason` requires both matcha cups and excludes single-serve oolong. [tiramisu-teas-1-...-02.jpg](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/chagee/tiramisu-teas-1-1714832280077078-02.jpg) (`ad_101`, both matcha presentations) fails `paid_pickup_cancellation_rate` (`8.91% > 8%`); [tiramisu-teas-1-...-01.jpg](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/chagee/tiramisu-teas-1-1714832280077078-01.jpg) (`ad_102`) is single-serve Da Hong Pao oolong (excluded). Placement is blocked (`[]`, `$135` unallocated), yet `output.csv` funded `ad_102` `$135`.
  - **Forbidden shoe colorway (`case_588`)**: `ad_limits.reason` reserves the black SKU (`all-black shoe`) and forbids the white SKU. [air-monarch-work-...jpg](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/nike/air-monarch-work-3422506447952881.jpg) (`ad_218`) is all-black; [air-monarch-on-and-off-field-...jpg](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/nike/air-monarch-on-and-off-field-1362780035846833.jpg) (`ad_219`) is white. `output.csv` funded `ad_219` `$125` instead of `ad_218` `$125`.
  - **Text-only ad in video-only slot (`case_236`)**: `ad_12` has `media_path=""`; `ad_13` has [scheduled-pickup-...mp4](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/starbucks/scheduled-pickup-1094349916323568.mp4). Clearance requires showing a pickup-time choice in the video itself, yet `output.csv` funded `ad_12` `$130` instead of `ad_13` `$105`.
  - **Excluded video cut / spillover (`case_237`, `case_614`)**: `case_237` excludes live performer (`ad_21`, `secret-santa-jeff-6s`) and requires silent graphic (`ad_23`, `secret-santa-shushing-santa-10s`); `output.csv` funded `ad_21` `$135`. `case_614` clears live postal booth (`ad_21`, `$116` cap) and excludes animated-only (`ad_23`); `output.csv` funded `ad_21` `$116` **and** spilled `$19` into excluded `ad_23`.
  - **Other visual / CTA / cover / copy / window mismatches**:
    - `case_625` funded `ad_75` (`Learn More`) instead of `ad_76` (`Book Now`).
    - `case_103` funded `ad_54` ([ai-cost-ownership](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/ramp/ai-cost-ownership-2699190287187759.jpg), team/project/key) instead of `ad_55` ([ai-spend-visibility](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/ramp/ai-spend-visibility-29895819873336825.jpg), `"Trace changes by provider and model"`).
    - `case_188` funded `ad_33` ([...-01.jpg](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/dailyobjects/stack-leatherette-fit-and-finish-2566306807184176-01.jpg), multi-colorways) instead of `ad_34` ([...-03.jpg](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/dailyobjects/stack-leatherette-fit-and-finish-2566306807184176-03.jpg), dark-red in hand).
    - `case_241` funded `ad_210` ([FinServ guide cover](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/postman/api-platform-finserv-guide-4126846444292440.jpg)) in a general-edition-only slot (`ad_211`, [API Platform Engineering cover](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/postman/api-platform-guide-908447204974668.jpg)).
    - `case_93` funded `ad_215` ([silver iPhone](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/apple/iphone-trade-in-1446205074020714.jpg)) in a dark-device-only slot (`ad_214`, [dark phone](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/dataset/media/apple/android-trade-in-1059952120380116.jpg)).
    - `case_455` funded `ad_216` (English copy) in a Telugu-copy-only slot (`ad_217`).
    - Paired opposite-requirement cases (`case_305`/`case_409`, `case_268`/`case_627`, `case_216`/`case_456`, `case_126`/`case_228`, `case_71`/`case_192`, `case_86`/`case_397`, `case_246`/`case_379`, `case_391`/`case_435`, `case_376`/`case_536`, `case_249`/`case_394`) each funded the exact same variant in both opposite slots.
- **Expected Behavior**: Enforce creative/CTA/copy/media/playback-window clearance rules before ranking or funding; leave funds unallocated when no variant satisfies the placement clearance.
- **Proposed Regression Test** (`code/test_review_regressions.py`): `test_creative_eligibility_gates()`.

### Finding 3 (CRITICAL) — Discrete fixed-option bundle/knapsack cases (`case_293`, `case_442`) ignore fixed options and secondary caps
- **Files / Lines**: [terms.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/terms.py#L13-L27), [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L90-L128)
- **Affected Cases**: `case_293`, `case_442`.
- **Source Evidence**: Both requests define 3 non-proratable fixed booking options within `$120`:
  1. Seattle video (`ad_13`, `$60`): `12` orders, `3/20` uninstalls (`15%`).
  2. Boston text (`ad_12`, `$60`): `8` orders, `1/20` uninstalls (`5%`).
  3. Two-market bundle (`$42` `ad_13` + `$58` `ad_12` = `$100`): `17` orders, `1/12` Seattle + `1/18` Boston = `2/30` (`6.67%`), overlapping both standalone buys.
  `Planner` ignored the options and greedily allocated `$62` (`ad_13`) + `$58` (`ad_12`) in both cases.
- **Expected Behavior**:
  - `case_293` (account-wide `<= 10%` combined limit only): Book Seattle video (`$60` `ad_13/scope_291`) + Boston text (`$60` `ad_12/scope_292`) -> `$120` spent, `$0` unallocated, `20` orders, combined `(3+1)/(20+20) = 4/40 = 10.0% <= 10%`.
  - `case_442` (also `<= 12%` per-market cap): Seattle standalone (`15% > 12%`) violates the per-market cap; book the Two-market bundle (`$42` `ad_13/scope_293` + `$58` `ad_12/scope_294`) -> `$100` spent, `$20` unallocated, `17` orders, `8.33%` & `5.56% <= 12%`, combined `2/30 = 6.67% <= 10%`.
- **Proposed Regression Test** (`code/test_review_regressions.py`): `test_discrete_fixed_booking_options()`.

### Finding 4 (HIGH) — Evaluator checks structural/cutoff properties only and misses substantive reasoning and decision failures
- **Files / Lines**: [evaluator.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/evaluator.py#L114), [evaluator.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/evaluator.py#L176-L277), [main.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/main.py#L49-L61), [run.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/run.py#L48-L71)
- **Source Evidence**:
  - `creative` is parsed at `evaluator.py:114` and never checked anywhere in `evaluator.py`.
  - `evaluator.py:179-199` never recomputes `primary.value`, `primary.status`, `secondary.value`, `secondary.limit`, or `secondary.meets_limit` from SQLite, and never verifies that funded allocations actually satisfy `primary.status == "confirmed"` and `secondary.meets_limit is True`.
  - `evaluator.py` never checks prose rules (`shared_cap`, `threshold_commit`, `reservation_math`, `worst_case_cohort`, discrete options, dual-secondary gates, creative/media gates), `comparisons_json` arm metrics/`test_fit`/`fits_deadline` arithmetic, or missing `ab_tests` comparisons.
  - `main.py:57-59` returns exit code `0` even when `n_fail > 0` if `loud` is empty, and `run.py` vs `evaluator.py` overwrite [evaluation.md](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/evaluation/evaluation.md) with conflicting schemas.
- **Expected Behavior**: Recompute metrics from SQLite, verify primary-confirmed & secondary-pass on funded pairs, check comparison/test-fit/creative-citation provenance and family rules, and fail non-zero on substantive errors.
- **Proposed Regression Test** (`code/test_review_regressions.py`): `test_evaluator_catches_substantive_errors()`.

### Finding 5 (HIGH) — Suppressed A/B comparisons (`case_642`, `case_643`), row-level `ab_tests` cutoff omission, and refill pooling in `evidence.py`
- **Files / Lines**: [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L202-L204), [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L221-L228), [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L522-L523), [evidence.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/evidence.py#L305-L323)
- **Source Evidence**:
  - `planner.py:522-523` suppresses `_analyzed_comparisons` for `worst_case_cohort`, omitting `ab-test_642` (`case_642`) and `ab-test_643` (`case_643`) from `comparisons_json`.
  - `planner.py:203` filters `ab_rows` by `comparison_id` without checking `r["reported_on"] <= as_of` per row.
  - `evidence.py:305-323` (`arm_totals`) does not filter `ab_tests.reported_on <= as_of` and does not exclude contaminated `is_refill(...)` deliveries (`ab-test_52/219/541/596`) from credited arm totals.
  - `planner.py:221,228` produces `"secondary secondary pending"` (e.g., `case_85`).
- **Expected Behavior**: Include visible `ab_tests` for `case_642`/`case_643`, filter `ab_tests` rows by `reported_on <= as_of`, exclude refills in `arm_totals`, and fix the duplicate word `"secondary"`.
- **Proposed Regression Test** (`code/test_review_regressions.py`): `test_ab_linkage_and_refill_isolation()`.

### Finding 6 (HIGH) — Proposed tests copy completed/confounded `varied`/`held_fixed`, misstate `fits_deadline` failure, and contradict `CTA`
- **Files / Lines**: [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L283-L300), [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L337-L340)
- **Affected Cases**: `case_01`, `case_32`, `case_78`, `case_88`, `case_216`, `case_433`, `case_455`, `case_641` (and similar).
- **Source Evidence**:
  - `planner.py:285-299` copies `analyzed[0]["varied"][0]` and `analyzed[0]["held_fixed"]` into the proposed test (`case_01` proposes `"video attached versus text only"` instead of Seattle opening scene; `case_32` proposes the confounded 2-factor change `"cup composition and featured flavor"`; `case_78`/`case_216`/`case_455` copy placeholder `"The planned comparison changed the presentation..."` into `varied` and `creative_recommendations_json`).
  - `case_641` (`ab-test_641`) changed both language (English -> Telugu) and CTA (`Shop Now` -> `Learn More`), yet `output.csv` does not flag the confounding when answering `"what can the team credit to the translation?"`.
  - `case_88` (`fits_budget = false`, `fits_deadline = true`) triggers `if not feasible_slots:` (`planner.py:337`) and emits `"No signed slot is feasible by 2026-01-31: the inventory or timing..."`, falsely blaming the deadline.
  - `case_433` asks to `"Keep the general PDF and current CTA"`, yet `planner.py:289` sets `varied=["call to action"]` while `held_fixed` also contains `"call to action"`.
- **Expected Behavior**: Derive proposed `varied`/`held_fixed` from the proposed change only (never copying confounded/completed descriptions or keeping an element in both lists), flag confounded A/B designs, and distinguish budget-infeasible vs deadline-infeasible messages.
- **Proposed Regression Test** (`code/test_review_regressions.py`): `test_proposed_comparison_isolation_and_feasibility()`.

### Finding 7 (MEDIUM) — Sparse `creative_recommendations_json`, ignored peer benchmarks (`benchmark_peer`), and unchecked dual secondary / mixed-delivery guards
- **Files / Lines**: [planner.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/planner.py#L353-L421), [evidence.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/evidence.py#L160-L185), [evidence.py](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/evidence.py#L204-L244), [code/README.md](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/code/README.md)
- **Source Evidence**:
  - Only `54/500` cases emit non-empty `creative_recommendations_json` (`263/317` creative-related questions emit `[]`; `case_11` emits a false positive).
  - `0/57` `benchmark_peer` cases cite their named peer `delivery_id` (e.g., `delivery_1963` in `case_46`, `delivery_1967` in `case_57`) in `evidence_refs_json` or evaluate goal/audience/window comparability in `rationale`.
  - 10 cases (`case_76`, `case_189`, `case_209`, `case_349`, `case_358`, `case_380`, `case_382`, `case_389`, `case_429`, `case_431`) carry a second metric in `secondary_reports.sqlite` (e.g., `case_382`/`case_429` separately require `live_mode_misrouting_rate == 0`) that `evidence._secondary_metric` ignores (happens to be `0/N` in current data).
  - `evidence._primary_metric` and `_secondary_metric` would sum spend across a mixed pending+confirmed multi-delivery slot while only summing confirmed outcomes (0 mixed slots exist in the current dataset).
  - `code/README.md` omits `code/main.py`, `code/evaluator.py`, comparison usage, and evaluator review mechanics required by [SUBMISSION.md](file:///home/rehaan-ahmad/projects/hackerrank-orchestrate-december26/SUBMISSION.md#L13).
- **Proposed Regression Test** (`code/test_review_regressions.py`): `test_peer_benchmark_and_dual_secondary_gates()`.

---

## 4. Independent Calculation of the 10 Most Error-Prone Request Cases vs `output.csv`

| `case_id` | Raw Data Facts (`as_of`, SQLite, Media/Text) | Expected Allocation & Key Output | Actual in `output.csv` |
| :--- | :--- | :--- | :--- |
| **`case_54`** | `ad_41/scope_336`: spend `$1453.08`, out `108` (`outcome-report` revision `108` over `228`), sec `7.63%` (`90/1180 <= 10%`), block `$150` -> `floor(150/1453.08*108) = 11`. `ad_42/scope_336`: spend `$1453.08`, out `156`, sec `7.41%` (`72/972`), block `$71` -> `floor(71/1453.08*156) = 7`. | `ad_41/scope_336: $150` (`$10` unallocated); forecast `11` | `[]` (`$160` unallocated) |
| **`case_293`** | Options (`budget $120`, combined `<= 10%`): Seattle `ad_13/scope_291` `$60` (`12` ord, `3/20`); Boston `ad_12/scope_292` `$60` (`8` ord, `1/20`); Bundle `$42+$58` (`17` ord, `2/30`). Opt1+Opt2 = `20` ord, `4/40 = 10.0% <= 10%`. | `ad_13/scope_291: $60`, `ad_12/scope_292: $60` (`$0` unallocated) | `ad_13: $62`, `ad_12: $58` |
| **`case_442`** | Same 3 options + `<= 12%` per-market cap. Opt1 (`3/20 = 15% > 12%`) fails; Bundle gives `1/12 = 8.33%` & `1/18 = 5.56% <= 12%`, combined `2/30 = 6.67% <= 10%`, `17` ord. | `ad_13/scope_293: $42`, `ad_12/scope_294: $58` (`$20` unallocated) | `ad_13: $62`, `ad_12: $58` (`$0` unallocated) |
| **`case_639`** | `ad_188/scope_1455` (`$4.28`, `9/107 = 8.41% <= 10%`), `ad_71` (`$7.23`, `10/109 = 9.17%`). Storefront image shows Sambhajinagar address at bottom; full image locked (crop forbidden). | `[]` (`$150` unallocated) | `ad_188/scope_1455: $150` |
| **`case_513`** | `ad_101/scope_1323` (`...-02.jpg`, both matcha cups): `31/348 = 8.91% > 8%` (fails). `ad_102/scope_1323` (`...-01.jpg`, single-serve oolong): `5.88%`, excluded by `ad-limit`. | `[]` (`$135` unallocated) | `ad_102/scope_1323: $135` |
| **`case_588`** | Black SKU slot (`all-black shoe` required, white SKU forbidden). `ad_218` (`air-monarch-work`, black): `$7.51`, `23/322 = 7.14%`. `ad_219` (`air-monarch-on-and-off-field`, white): `$5.57`, `28/399 = 7.02%`. | `ad_218/scope_1353: $125` | `ad_219/scope_1353: $125` |
| **`case_236`** | Video slot requiring pickup-time choice in video. `ad_12/scope_1179`: `$6.41`, `24/368 = 6.52%`, `media=""` (no video). `ad_13/scope_1179`: `$6.41`, `32/408 = 7.84%`, video `.mp4`, cap `$105`. | `ad_13/scope_1179: $105` (`$25` unallocated) | `ad_12/scope_1179: $130` |
| **`case_237`** | Silent graphic cut required, live performer excluded. `ad_21/scope_1181` (`secret-santa-jeff-6s`): `$5.14`, `18/360 = 5.0%`. `ad_23/scope_1181` (`secret-santa-shushing-santa-10s`): `$5.14`, `12/264 = 4.55%`. | `ad_23/scope_1181: $135` | `ad_21/scope_1181: $135` |
| **`case_614`** | Live postal booth required (`ad_21`, cap `$116`, `$5.35`, `24/480 = 5.0%`), animated-only card excluded (`ad_23`, `$5.35`, `16/352 = 4.55%`). | `ad_21/scope_1373: $116` (`$19` unallocated) | `ad_21: $116` **+** `ad_23: $19` |
| **`case_625`** | Direct-booking `Book Now` + E-Tech Electric trim required. `ad_75/scope_1375` (`Learn More`): `$6.27`, `14.0%`, cap `$155`. `ad_76/scope_1375` (`Book Now`): `$6.27`, `14.29%`, cap `$128`. | `ad_76/scope_1375: $128` (`$27` unallocated) | `ad_75/scope_1375: $155` |

---

## 5. Proposed Dedicated Regression Test File (`code/test_review_regressions.py`)

Below is a proposed regression test suite for OpenCode/Rehaan to add as `code/test_review_regressions.py` once the fixes are applied:

```python
"""Regression tests for independent review findings (add to code/test_review_regressions.py)."""

import copy
import json
import math
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from evaluator import evaluate
from evidence import Evidence
from planner import Planner
from run import build


def _alloc_map(row):
    return {
        (a["ad_variant_id"], a["scope"]["scope_id"]): float(a["allocation_usd"])
        for a in json.loads(row["allocations_json"])
    }


def test_block_reservation_max_outcomes(by_id):
    expected = {
        "case_54": {("ad_41", "scope_336"): 150.0},
        "case_63": {("ad_28", "scope_345"): 131.0},
        "case_197": {("ad_76", "scope_417"): 142.0},
        "case_247": {("ad_132", "scope_451"): 107.0},
        "case_307": {("ad_42", "scope_480"): 151.0},
        "case_308": {("ad_131", "scope_482"): 112.0},
        "case_440": {("ad_29", "scope_556"): 138.0},
        "case_477": {("ad_12", "scope_568"): 116.0},
        "case_520": {("ad_13", "scope_596"): 123.0},
        "case_586": {("ad_75", "scope_638"): 139.0},
    }
    for cid, want in expected.items():
        got = _alloc_map(by_id[cid])
        assert got == want, f"{cid}: expected {want}, got {got}"


def test_discrete_fixed_booking_options(by_id):
    assert _alloc_map(by_id["case_293"]) == {
        ("ad_13", "scope_291"): 60.0,
        ("ad_12", "scope_292"): 60.0,
    }
    assert float(by_id["case_293"]["unallocated_budget_usd"]) == 0.0
    assert _alloc_map(by_id["case_442"]) == {
        ("ad_13", "scope_293"): 42.0,
        ("ad_12", "scope_294"): 58.0,
    }
    assert float(by_id["case_442"]["unallocated_budget_usd"]) == 20.0


def test_creative_eligibility_gates(by_id):
    assert _alloc_map(by_id["case_639"]) == {}
    assert _alloc_map(by_id["case_513"]) == {}
    assert _alloc_map(by_id["case_588"]) == {("ad_218", "scope_1353"): 125.0}
    assert _alloc_map(by_id["case_236"]) == {("ad_13", "scope_1179"): 105.0}
    assert _alloc_map(by_id["case_237"]) == {("ad_23", "scope_1181"): 135.0}
    assert _alloc_map(by_id["case_614"]) == {("ad_21", "scope_1373"): 116.0}
    assert _alloc_map(by_id["case_625"]) == {("ad_76", "scope_1375"): 128.0}
    assert _alloc_map(by_id["case_103"]) == {("ad_55", "scope_1115"): 108.0}
    assert _alloc_map(by_id["case_188"]) == {("ad_34", "scope_1156"): 118.0}
    assert _alloc_map(by_id["case_241"]) == {("ad_211", "scope_1186"): 140.0}
    assert _alloc_map(by_id["case_93"]) == {("ad_214", "scope_1108"): 155.0}
    assert _alloc_map(by_id["case_455"]) == {("ad_217", "scope_1301"): 120.0}


def test_ab_linkage_and_refill_isolation(ev, by_id):
    for cid, comp_id in (("case_642", "ab-test_642"), ("case_643", "ab-test_643")):
        comps = json.loads(by_id[cid]["comparisons_json"])
        assert any(c.get("comparison_id") == comp_id for c in comps), f"{cid} missing {comp_id}"
    totals = ev.arm_totals("ab-test_52", ev.request("case_52"))
    assert "delivery_623" not in totals["arm_02"]["deliveries"]


def test_proposed_comparison_isolation_and_feasibility(ev, by_id):
    pl = Planner(ev)
    row01, _ = pl.plan(ev.request("case_01", sample=True))
    prop01 = [c for c in json.loads(row01["comparisons_json"]) if c["status"] == "proposed"][0]
    assert "video attached versus text only" not in " ".join(prop01["varied"]).lower()

    prop88 = [c for c in json.loads(by_id["case_88"]["comparisons_json"]) if c["status"] == "proposed"][0]
    assert prop88["fits_deadline"] is True and prop88["fits_budget"] is False
    assert "too late" not in prop88["decision_rule"].lower() and "by 2026-01-31" not in prop88["decision_rule"]

    prop433 = [c for c in json.loads(by_id["case_433"]["comparisons_json"]) if c["status"] == "proposed"][0]
    assert not (set(v.lower() for v in prop433["varied"]) & set(h.lower() for h in prop433["held_fixed"]))


def test_peer_benchmark_and_dual_secondary_gates(by_id):
    refs46 = json.loads(by_id["case_46"]["evidence_refs_json"])
    assert any(r["source_id"] == "delivery_1963" for r in refs46)


def test_evaluator_catches_substantive_errors(tmp_bad_csv_path):
    n_fail, _n_review, _n_pass, _loud = evaluate(output_path=tmp_bad_csv_path)
    assert n_fail > 0
```

---

## 6. Recommended Fix Order

1. **Unblock `max_confirmed_outcomes` block reservations** in `planner.py` / `evidence.py` (10 cases).
2. **Add discrete fixed-option knapsack + combined/per-market secondary constraint solver** for `case_293` and `case_442`.
3. **Implement creative/media/CTA/copy/playback-window eligibility gates** across the 51 gated cases and populate `creative_recommendations_json` accurately (including fixing the 6 missing samples and `case_11`).
4. **Fix `comparisons_json` and `evidence.py`**: include `ab-test_642`/`ab-test_643`, enforce `ab_tests.reported_on <= as_of` per row, exclude refills in `arm_totals`, decouple proposed tests from completed/confounded `changed_element` text, fix `case_88` and `case_433` feasibility/varied wording, cite/evaluate peer benchmarks (`benchmark_peer`), and enforce dual-secondary gates.
5. **Strengthen `evaluator.py`**, reconcile `run.py` vs `evaluator.py` `evaluation/evaluation.md` output, return non-zero from `main.py` on `n_fail > 0`, add `code/test_review_regressions.py`, update `code/README.md`, and rerun `python3 code/main.py`.
