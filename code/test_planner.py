"""Acceptance tests for the planner (code/REQUIREMENTS.md §6, audited in code/DECISIONS.md §3).

Run: python3 code/test_planner.py
Assert-based, no framework. Labels: [C] contract, [S] sample, [P] project, [Q] question/DB-derived.
"""

import copy
import csv
import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from evidence import DATASET, Evidence
from planner import Planner
import terms
from run import build
from validate import validate_rows

ev = Evidence()
planner = Planner(ev)
CHECKS = 0


def check(condition, message):
    global CHECKS
    CHECKS += 1
    assert condition, message


def close(a, b):
    return a is not None and b is not None and abs(float(a) - float(b)) <= 0.011


def alloc_map(row):
    return {(a["ad_variant_id"], a["scope"]["scope_id"]): float(a["allocation_usd"])
            for a in json.loads(row["allocations_json"])}


ROWS, _TRACES = build(ev)
BY_ID = {r["case_id"]: r for r in ROWS}


def test_contract_coverage():
    """[C] Header, 500 rows, budget reconciliation, eligibility/caps (via validator + spot sums)."""
    check(len(ROWS) == 500, "expected 500 rows")
    check({r["case_id"] for r in ROWS} == {r["case_id"] for r in ev.requests()}, "case coverage")
    errors = validate_rows(ROWS, ev, header=["case_id", "allocations_json", "unallocated_budget_usd",
                                              "decision_metrics_json", "creative_recommendations_json",
                                              "comparisons_json", "evidence_refs_json", "rationale"])
    check(errors == [], f"validator errors: {errors[:5]}")
    for row in ROWS:
        req = ev.request(row["case_id"])
        total = sum(float(a["allocation_usd"]) for a in json.loads(row["allocations_json"]))
        check(abs(total + float(row["unallocated_budget_usd"]) - float(req["budget_usd"])) <= 0.005,
              f"{row['case_id']} budget reconciliation")
        check(bool(row["rationale"].strip()), f"{row['case_id']} rationale non-empty")
    print("  contract: 500 rows valid, budgets reconcile")


def test_samples_reproduced():
    """[S] Planner reproduces all 37 worked plans' allocations, metrics, and budgets exactly."""
    plans = {r["case_id"]: r for r in
             csv.DictReader(open(DATASET / "sample_output.csv", encoding="utf-8"))}
    for cid, plan in plans.items():
        row, _ = planner.plan(ev.request(cid, sample=True))
        check(alloc_map(row) == alloc_map(plan), f"{cid} allocations {alloc_map(row)} != {alloc_map(plan)}")
        check(float(row["unallocated_budget_usd"]) == float(plan["unallocated_budget_usd"]),
              f"{cid} unallocated")
        got = {(m["ad_variant_id"], m["scope"]["scope_id"]): m
               for m in json.loads(row["decision_metrics_json"])}
        for want in json.loads(plan["decision_metrics_json"]):
            g = got[(want["ad_variant_id"], want["scope"]["scope_id"])]
            check(g["primary"]["status"] == want["primary"]["status"]
                  and ((g["primary"]["value"] is None and want["primary"]["value"] is None)
                       or close(g["primary"]["value"], want["primary"]["value"])),
                  f"{cid} primary {want['ad_variant_id']}")
            check(g["secondary"]["status"] == want["secondary"]["status"]
                  and g["secondary"]["meets_limit"] == want["secondary"]["meets_limit"]
                  and ((g["secondary"]["value"] is None and want["secondary"]["value"] is None)
                       or close(g["secondary"]["value"], want["secondary"]["value"])),
                  f"{cid} secondary {want['ad_variant_id']}")
            if "spend_usd" in want:
                check(close(g.get("spend_usd"), want["spend_usd"])
                      and g.get("qualifying_outcomes") == want["qualifying_outcomes"],
                      f"{cid} spend/outcomes {want['ad_variant_id']}")
    print("  samples: 37/37 allocations, metrics, budgets reproduced")


def test_named_cases():
    """[Q] Case-specific expectations derived from explicit question/DB arithmetic."""
    # Shared cap: newest statement binds (case_82: 110, not the older 133).
    total82 = sum(alloc_map(BY_ID["case_82"]).values())
    check(total82 <= 110 and total82 < 133, f"case_82 shared cap {total82}")
    for req in ev.requests():
        shared = terms.shared_cap(req["question"], req["as_of"])
        if shared:
            total = sum(v for (a, _), v in alloc_map(BY_ID[req["case_id"]]).items()
                        if not shared["ads"] or a in shared["ads"])
            check(total <= shared["cap_usd"] + 1e-9,
                  f"{req['case_id']} shared cap {total} > {shared['cap_usd']}")
    # Reservations: winner / negative-net hold.
    check(alloc_map(BY_ID["case_59"]) == {("ad_101", "scope_340"): 135.0}, "case_59 winner")
    check(alloc_map(BY_ID["case_145"]) == {("ad_92", "scope_389"): 125.0}, "case_145 winner")
    check(alloc_map(BY_ID["case_470"]) == {} and float(BY_ID["case_470"]["unallocated_budget_usd"]) == 135,
          "case_470 negative nets must hold")
    # Stated-contribution flips (same ads, different per-case terms).
    for cid, ad in (("case_36", "ad_09"), ("case_532", "ad_11"), ("case_44", "ad_50"),
                    ("case_569", "ad_51"), ("case_158", "ad_123"), ("case_296", "ad_124")):
        funded = {a for a, _ in alloc_map(BY_ID[cid])}
        check(funded == {ad}, f"{cid} should fund {ad}, got {funded}")
    # Thresholds: no funded pair below the stated floor; rationale names it.
    for req in ev.requests():
        n = terms.outcome_threshold(req["question"])
        if not n:
            continue
        for (ad, scope_id) in alloc_map(BY_ID[req["case_id"]]):
            slot = ev.slot(ad, scope_id, req)
            check((slot["qualifying_outcomes"] or 0) >= n, f"{req['case_id']} below threshold")
        check(str(n) in BY_ID[req["case_id"]]["rationale"], f"{req['case_id']} rationale names N")
    # Signed test slots (A3/A11): costs, dates, fit flags.
    expect = {
        "case_50": (50, 51, True, True, "2026-01-31"), "case_88": (50, 17, False, True, "2026-01-31"),
        "case_138": (46, 46, True, True, "2026-12-13"), "case_426": (46, 46, True, False, "2026-12-14"),
        "case_433": (22, 30, True, True, "2026-02-25"), "case_459": (28, 30, True, False, "2026-02-26"),
    }
    for cid, (est, avail, fits_b, fits_d, result) in expect.items():
        prop = [c for c in json.loads(BY_ID[cid]["comparisons_json"]) if c["status"] == "proposed"]
        check(len(prop) == 1, f"{cid} expected one proposed test")
        p = prop[0]
        check((float(p["estimated_cost_usd"]), float(p["available_for_test_usd"]),
               p["fits_budget"], p["fits_deadline"], p["result_date"]) == (est, avail, fits_b, fits_d, result),
              f"{cid} signed slot fit {p}")
    # Worst-case cohorts.
    check(alloc_map(BY_ID["case_642"]) == {("ad_191", "scope_1462"): 140.0}, "case_642 worst-case funds")
    check(alloc_map(BY_ID["case_643"]) == {}, "case_643 worst-case holds")
    check("3" in BY_ID["case_643"]["rationale"] and "2%" in BY_ID["case_643"]["rationale"],
          "case_643 rationale states worst case")
    # Pending audit defers the named ad (case_189: ad_140 secondary pending).
    check("ad_140" not in {a for a, _ in alloc_map(BY_ID["case_189"])}, "case_189 defers pending ad")
    # Language eligibility: only te-IN scope funded in the Telugu cases.
    for cid in ("case_640", "case_641"):
        funded_scopes = {s for _, s in alloc_map(BY_ID[cid])}
        check(all(ev.scope(s)["language"] == "te-IN" for s in funded_scopes),
              f"{cid} funded scope language {funded_scopes}")
    # Brief rules: case_275 new brief (null base); case_570 forbids a new asset.
    rec275 = json.loads(BY_ID["case_275"]["creative_recommendations_json"])
    check(any(r["ad_variant_id"] is None for r in rec275), "case_275 null-base brief")
    rec570 = json.loads(BY_ID["case_570"]["creative_recommendations_json"])
    check(all(r["ad_variant_id"] is not None for r in rec570), "case_570 no null-base rec")
    # Placement approval element kept visible.
    rec61 = json.loads(BY_ID["case_61"]["creative_recommendations_json"])
    check(rec61 and "football-season" in rec61[0]["element"], "case_61 placement element")
    # Contaminated refill excluded from credited arm totals.
    comps52 = json.loads(BY_ID["case_52"]["comparisons_json"])
    analyzed52 = [c for c in comps52 if c["status"] == "analyzed"]
    check(analyzed52 and "delivery_623" in analyzed52[0]["finding"]
          and "excluded" in analyzed52[0]["finding"], "case_52 refill excluded from credited arm")
    print("  named cases: shared caps, reservations, flips, thresholds, signed slots, "
          "worst-case, language, briefs, placement, contamination")


def test_determinism_and_validator():
    """[P] Reproducibility and validator behavior on mutated rows."""
    subset = ev.requests()[:25]
    first = {r["case_id"]: planner.plan(r)[0] for r in subset}
    second = {r["case_id"]: planner.plan(r)[0] for r in reversed(subset)}
    for cid, row in first.items():
        check(row == second[cid], f"{cid} nondeterministic or order-dependent")
    mutated = copy.deepcopy(ROWS[:50])
    target = mutated[0]
    allocs = json.loads(target["allocations_json"])
    if allocs:
        allocs[0]["allocation_usd"] = float(allocs[0]["allocation_usd"]) + 100000
        target["allocations_json"] = json.dumps(allocs)
    errors = validate_rows(mutated, ev)
    check(any(target["case_id"] in e for e in errors), "validator must flag inflated allocation")
    # No case-specific branches or network imports in planner/terms/run sources.
    for name in ("planner.py", "terms.py", "run.py"):
        src = (pathlib.Path(__file__).parent / name).read_text(encoding="utf-8")
        check(not re.search(r"case_\d", src), f"{name} contains a hard-coded case id")
        check("import urllib" not in src and "import requests" not in src
              and "import socket" not in src, f"{name} network import")
    print("  determinism: identical rows on rerun/shuffle; validator flags mutations")


def main():
    check(len({r["case_id"] for r in ROWS}) == 500, "500 unique scored rows")
    test_contract_coverage()
    test_samples_reproduced()
    test_named_cases()
    test_determinism_and_validator()
    print(f"OK — {CHECKS} checks passed")


if __name__ == "__main__":
    main()
