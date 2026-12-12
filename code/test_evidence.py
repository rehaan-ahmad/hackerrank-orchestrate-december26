"""Assert-based checks for ``code/evidence.py`` against the 37 worked plans.

Run: python3 code/test_evidence.py
No frameworks, no fixtures: every assertion re-derives a fact from the dataset and
compares it with the published sample output or a directly recorded value.
"""

import csv
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from evidence import DATASET, Evidence

ev = Evidence()
CHECKS = 0


def check(condition, message):
    global CHECKS
    CHECKS += 1
    assert condition, message


def close(a, b):
    return a is not None and b is not None and abs(float(a) - float(b)) <= 0.011


def sample_plans():
    with open(DATASET / "sample_output.csv", encoding="utf-8", newline="") as fh:
        return {row["case_id"]: row for row in csv.DictReader(fh)}


def test_decision_metrics(plans):
    """All 270 sample decision-metric objects reproduce from visible records."""
    compared = 0
    for case_id, plan in plans.items():
        req = ev.request(case_id, sample=True)
        for want in json.loads(plan["decision_metrics_json"]):
            got = ev.slot(want["ad_variant_id"], want["scope"]["scope_id"], req)
            label = f"{case_id} {want['ad_variant_id']}/{want['scope']['scope_id']}"
            check(got["primary"]["name"] == want["primary"]["name"], label)
            check(got["primary"]["status"] == want["primary"]["status"],
                  f"{label} primary status {got['primary']['status']} != {want['primary']['status']}")
            if want["primary"]["value"] is None:
                check(got["primary"]["value"] is None, f"{label} expected null primary")
            else:
                check(close(got["primary"]["value"], want["primary"]["value"]),
                      f"{label} primary {got['primary']['value']} != {want['primary']['value']}")
            if "spend_usd" in want:
                check(close(got["spend_usd"], want["spend_usd"]), f"{label} spend")
                check(got["qualifying_outcomes"] == want["qualifying_outcomes"],
                      f"{label} outcomes {got['qualifying_outcomes']} != {want['qualifying_outcomes']}")
            ws, gs = want["secondary"], got["secondary"]
            check(gs["name"] == ws["name"] and gs["status"] == ws["status"], f"{label} secondary name/status")
            check(gs["operator"] == ws["operator"] and close(gs["limit"], ws["limit"]), f"{label} secondary limit")
            check(gs["meets_limit"] == ws["meets_limit"], f"{label} meets_limit")
            if ws["value"] is None:
                check(gs["value"] is None, f"{label} expected null secondary")
            else:
                check(close(gs["value"], ws["value"]), f"{label} secondary {gs['value']} != {ws['value']}")
            compared += 1
    check(compared == 270, f"expected 270 decision objects, checked {compared}")
    print(f"  decision metrics: {compared}/270 reproduced")


def test_allocations(plans):
    """Eligibility, shared caps, ad limits, and budget reconciliation on all 37 plans."""
    scopes_seen = 0
    funding_orders = 0
    for case_id, plan in plans.items():
        req = ev.request(case_id, sample=True)
        budget = float(req["budget_usd"])
        allocations = json.loads(plan["allocations_json"])
        used: dict[str, float] = {}
        for alloc in allocations:
            slot = ev.slot(alloc["ad_variant_id"], alloc["scope"]["scope_id"], req)
            label = f"{case_id} {alloc['ad_variant_id']}/{alloc['scope_id'] if 'scope_id' in alloc else alloc['scope']['scope_id']}"
            check(slot["eligible"], f"{label} allocated to an ineligible scope")
            amount = float(alloc["allocation_usd"])
            check(amount > 0, f"{label} zero-dollar allocation")
            if slot["ad_limit_usd"] is not None:
                check(amount <= slot["ad_limit_usd"] + 1e-9, f"{label} exceeds ad limit")
            used[alloc["scope"]["scope_id"]] = used.get(alloc["scope"]["scope_id"], 0) + amount
            funding_orders += 1
        for scope_id, total in used.items():
            cap = ev.scope(scope_id)["max_spend_usd"]
            if cap is not None:
                check(total <= cap + 1e-9, f"{case_id} {scope_id} exceeds shared scope cap")
            scopes_seen += 1
        allocated = sum(float(a["allocation_usd"]) for a in allocations)
        unallocated = float(plan["unallocated_budget_usd"])
        check(abs(allocated + unallocated - budget) < 1e-9, f"{case_id} budget does not reconcile")
        check(allocated <= budget + 1e-9, f"{case_id} over budget")
        check(allocated + unallocated <= budget + 1e-9, f"{case_id} over budget")
        # every funded pair passed its secondary check and primary was confirmed
        for alloc in allocations:
            slot = ev.slot(alloc["ad_variant_id"], alloc["scope"]["scope_id"], req)
            check(slot["secondary"]["meets_limit"] is True, f"{case_id} funded a failing secondary")
            check(slot["primary"]["status"] == "confirmed", f"{case_id} funded an unconfirmed primary")
    check(funding_orders == 59, f"expected 59 allocations, saw {funding_orders}")
    print(f"  allocations: 59/59 within eligibility, ad limit and shared scope cap")


def test_pending_semantics():
    """A null numerator visible at the cutoff is pending, even if it later settles."""
    req = ev.request("case_01", sample=True)
    slot = ev.slot("ad_12", "scope_29", req)
    check(slot["secondary"]["status"] == "pending", "delivery_04 should be pending")
    check(slot["secondary"]["value"] is None and slot["secondary"]["meets_limit"] is None,
          "pending secondary must not carry a value")
    # the settled sibling report is dated after as_of and must not leak in
    settled = [r for r in ev._read("_secondary", "secondary_reports")
               if r["delivery_id"] == "delivery_04" and r["reported_on"] <= req["as_of"]]
    check(all(r["numerator"] is None for r in settled), "future report leaked into the cutoff")
    # confirmed slot in the same case still uses the visible count
    video = ev.slot("ad_13", "scope_110", req)
    check(video["secondary"]["status"] == "confirmed" and close(video["secondary"]["value"], 12.0),
          "Boston video uninstalls should be 3/25 = 12%")
    print("  pending/confirmed: case_01 matches the sample")


def test_ad_limit_selection():
    """Only rows effective and published by the cutoff can raise a cap."""
    # case_62: a signed $125 clearance is published on the cutoff but effective 4 days later
    limit = ev.ad_limit("ad_135", "scope_674", "2026-10-07")
    check(limit is not None and limit["max_spend_usd"] == 0.0,
          "future-effective clearance must not be selected")
    # case_59: the approved full-block terms, not the later next-cycle revision
    limit = ev.ad_limit("ad_101", "scope_340", "2026-07-24")
    check(limit["limit_id"] == "ad-limit_737" and limit["max_spend_usd"] == 135.0,
          "case_59 should use the approved $135 block")
    terms = ev.reservation_terms("ad_101", "scope_340", "2026-07-24")
    check(close(terms["contribution_per_order_usd"], 9.20), "case_59 contribution should be $9.20")
    # case_636: the signed Northeast cap binds at $90 inside a $150 scope
    req = ev.request("case_636", sample=True)
    slot = ev.slot("ad_139", "scope_327", req)
    check(slot["ad_limit_usd"] == 90.0 and slot["scope_cap_usd"] == 150.0, "case_636 caps")
    print("  ad limits: cutoff, version, and binding-cap checks pass")


def test_stated_terms():
    """Question-stated contribution is parsed per case, never cached per campaign."""
    terms = {
        cid: ev.stated_contribution_terms(ev.request(cid)["question"])
        for cid in ("case_36", "case_158", "case_296", "case_532")
    }
    check(terms["case_36"] == {"ad_09": 22.0, "ad_11": 25.0}, f"case_36 terms {terms['case_36']}")
    check(terms["case_532"] == {"ad_09": 18.0, "ad_11": 25.0}, f"case_532 terms {terms['case_532']}")
    check(terms["case_158"]["ad_123"] == 22.0, "case_158 ad_123 should be $22")
    check(terms["case_296"]["ad_123"] == 18.0, "case_296 ad_123 should be $18")
    print("  reservation terms: text-parsed values differ per case as expected")


def test_comparison_and_test_fit():
    """Arm totals and proposed-test arithmetic match the worked samples."""
    req = ev.request("case_01", sample=True)
    arms = ev.arm_totals("ab-test_01", req)
    check(close(arms["arm_01"]["spend_usd"], 72) and close(arms["arm_02"]["spend_usd"], 72), "arm spend")
    check(arms["arm_01"]["qualifying_outcomes"] == 12 and arms["arm_02"]["qualifying_outcomes"] == 8,
          "arm outcomes")
    check(close(arms["arm_01"]["secondary_value"], 12.0) and close(arms["arm_02"]["secondary_value"], 4.0),
          "arm uninstall rates")
    check(close(arms["arm_01"]["cost_per_outcome"], 6) and close(arms["arm_02"]["cost_per_outcome"], 9),
          "arm cost per outcome")

    for case_id, allocations, want in (
        ("case_636", [{"allocation_usd": 90}], (50, 60, True)),
        ("case_637", [{"allocation_usd": 120}], (50, 30, False)),
    ):
        req = ev.request(case_id, sample=True)
        fit = ev.test_fit(req, allocations, 2 * 25)
        check((fit["estimated_cost_usd"], fit["available_for_test_usd"], fit["fits_budget"]) == want,
              f"{case_id} test fit {fit}")

    # a pooled arm: 14 arms span two deliveries; pooling must equal the delivery sums
    ab = ev._read("_ab", "ab_tests")
    counts: dict[tuple[str, str], int] = {}
    for row in ab:
        counts[(row["comparison_id"], row["arm_id"])] = counts.get((row["comparison_id"], row["arm_id"]), 0) + 1
    pooled = [(cid, arm) for (cid, arm), n in counts.items() if n > 1]
    check(len(pooled) == 14, f"expected 14 pooled arms, found {len(pooled)}")
    by_id = {r["delivery_id"]: r for r in ev._read("_deliveries", "delivery_report")}
    scope_case = {s["scope_id"]: s["case_id"] for s in ev._table("case_scopes") if s["case_id"]}
    comparison_id, arm = pooled[0]
    ids = ev.comparison(comparison_id)["arms"][arm]
    case_id = scope_case.get(by_id[ids[0]]["scope_id"])
    req = ev.request(case_id, sample=True) if case_id and case_id in {
        r["case_id"] for r in ev.requests(sample=True)
    } else None
    if req is not None:
        totals = ev.arm_totals(comparison_id, req)[arm]
        visible = [by_id[i] for i in ids if by_id[i]["delivery_date"] <= req["as_of"]]
        check(close(totals["spend_usd"], sum(float(d["spend_usd"]) for d in visible)),
              "pooled spend must equal the delivery sums")
        check(totals["pooled"] is True, "multi-delivery arm must be flagged as pooled")
    print("  comparisons: ab-test_01 totals, test fit, and arm pooling verified")


def test_video_citation():
    """The cited timestamp is the segment's own window, formatted mm:ss."""
    segments = ev.segments("delivery_03")
    target = next(s for s in segments if s["segment_report_id"] == "video-segment_02")
    check(target["citation"] == "00:03\u201300:04", f"citation {target['citation']}")
    check(close(target["retained_pct"], 84.1), "segment 3-4s retention")
    check(max(segments, key=lambda s: s["cta_clicks"])["segment_report_id"] == "video-segment_02",
          "3-4s segment should hold the most CTA clicks")
    # cumulative viewers: each segment ends where the next begins
    for delivery_id in {s["delivery_id"] for s in ev._table("video_segment_metrics")}:
        chain = ev.segments(delivery_id)
        for first, second in zip(chain, chain[1:]):
            check(first["playbacks_at_end"] == second["playbacks_at_start"],
                  f"{delivery_id} playback chain broken")
    print("  video: timestamp citation and playback chains verified")


def test_revisions_and_dashboards():
    """Newer snapshots replace older ones; dashboard exports never override a signed review."""
    # case_54: delivery_825 carries a cumulative 228 then a signed review of 108
    slot = ev.slot("ad_41", "scope_336", ev.request("case_54"))
    check(slot["qualifying_outcomes"] == 108, f"case_54 should use 108, got {slot['qualifying_outcomes']}")
    # case_209: 101/120 revised to 93/120 crosses the 80% floor (80.8% summed vs 77.5% revised)
    slot = ev.slot("ad_54", "scope_425", ev.request("case_209"))
    check(close(slot["secondary"]["value"], 77.5), f"case_209 rate {slot['secondary']['value']}")
    check(slot["secondary"]["meets_limit"] is False, "case_209 revised rate must fail the >= 80 floor")
    # case_323: a dashboard export of 27 must not replace the signed 13
    slot = ev.slot("ad_01", "scope_490", ev.request("case_323"))
    check(slot["qualifying_outcomes"] == 13, f"case_323 should keep 13, got {slot['qualifying_outcomes']}")
    # the two dashboard rows are the only ones in the dataset
    dashboards = [r for r in ev._read("_outcomes", "outcome_reports")
                  if r["stage"] == "outcome" and "dashboard" in (r["measurement_definition"] or "").lower()]
    check(len(dashboards) == 2, f"expected 2 dashboard outcome rows, found {len(dashboards)}")
    print("  revisions: newest snapshot wins; dashboard exports excluded")


def test_cutoff_excludes_future_reports():
    """Visible-only sums stay correct where later reports also exist."""
    slots_with_future = 0
    for plan in sample_plans().values():
        req = ev.request(plan["case_id"], sample=True)
        for want in json.loads(plan["decision_metrics_json"]):
            slot = ev.slot(want["ad_variant_id"], want["scope"]["scope_id"], req)
            reports = [
                r for r in ev._read("_secondary", "secondary_reports")
                if r["delivery_id"] in slot["deliveries"]
                and r["metric"] == req["secondary_metric"]
            ]
            visible = [r for r in reports if r["reported_on"] <= req["as_of"] and r["numerator"] is not None]
            future = [r for r in reports if r["reported_on"] > req["as_of"]]
            if future:
                slots_with_future += 1
                num = sum(r["numerator"] for r in visible)
                den = sum(r["denominator"] for r in visible)
                expected = round(num / den * 100, 2) if den else None
                check(slot["secondary"]["value"] == expected,
                      f"{plan['case_id']} used a post-cutoff secondary report")
    check(slots_with_future > 0, "expected some slots to have post-cutoff reports as a control")
    # case_01's Seattle text slot would read 0% if the 2026-06-08 report leaked in
    req = ev.request("case_01", sample=True)
    check(ev.slot("ad_12", "scope_29", req)["secondary"]["status"] == "pending",
          "case_01 Seattle text must stay pending")
    print(f"  cutoff: {slots_with_future} slots have post-cutoff secondary reports; none is used")


def main():
    plans = sample_plans()
    check(len(plans) == 37, "expected 37 sample plans")
    test_decision_metrics(plans)
    test_allocations(plans)
    test_pending_semantics()
    test_revisions_and_dashboards()
    test_ad_limit_selection()
    test_stated_terms()
    test_comparison_and_test_fit()
    test_video_citation()
    test_cutoff_excludes_future_reports()
    print(f"OK — {CHECKS} checks passed")


if __name__ == "__main__":
    main()
