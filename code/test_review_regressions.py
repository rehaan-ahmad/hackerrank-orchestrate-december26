"""Regression tests for the independent review findings that Rehaan approved.

Each test encodes the expected behavior for one accepted finding. Run:
    python3 code/test_review_regressions.py

Every expectation here was verified against dataset/*.sqlite and the request text
before the fix was written.
"""

from __future__ import annotations

import csv
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from evidence import Evidence  # noqa: E402
from planner import Planner  # noqa: E402
from run import build  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
ev = Evidence()
planner = Planner(ev)
ROWS, TRACES = build(ev)
BY_ID = {r["case_id"]: r for r in ROWS}

CHECKS = 0
FAILURES: list[str] = []


def check(cond, msg):
    global CHECKS
    CHECKS += 1
    if not cond:
        FAILURES.append(msg)
        print(f"FAIL: {msg}")


def alloc_map(row):
    return {(a["ad_variant_id"], a["scope"]["scope_id"]): float(a["allocation_usd"])
            for a in json.loads(row["allocations_json"])}


# ---------------------------------------------------------------- Finding 1
def test_block_reservations():
    """Max-outcome full-block reservations project floor(price/spend*outcomes) and fund best."""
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
        got = alloc_map(BY_ID[cid])
        check(got == want, f"{cid}: expected {want}, got {got}")
    # forecast carries projected_outcomes
    f54 = {m["ad_variant_id"]: m for m in json.loads(BY_ID["case_54"]["decision_metrics_json"])}
    check(f54["ad_41"].get("forecast", {}).get("projected_outcomes") == 11,
          f"case_54 forecast projected_outcomes: {f54['ad_41'].get('forecast')}")


# ---------------------------------------------------------------- Finding 3
def test_discrete_fixed_options():
    """Three fixed booking options: choose the subset maximizing orders under budget+secondary caps."""
    check(alloc_map(BY_ID["case_293"]) == {("ad_13", "scope_291"): 60.0,
                                           ("ad_12", "scope_292"): 60.0},
          f"case_293: {alloc_map(BY_ID['case_293'])}")
    check(float(BY_ID["case_293"]["unallocated_budget_usd"]) == 0.0,
          f"case_293 unallocated: {BY_ID['case_293']['unallocated_budget_usd']}")
    check(alloc_map(BY_ID["case_442"]) == {("ad_13", "scope_293"): 42.0,
                                           ("ad_12", "scope_294"): 58.0},
          f"case_442: {alloc_map(BY_ID['case_442'])}")
    check(float(BY_ID["case_442"]["unallocated_budget_usd"]) == 20.0,
          f"case_442 unallocated: {BY_ID['case_442']['unallocated_budget_usd']}")


# ---------------------------------------------------------------- Finding 2
def test_creative_eligibility_gates():
    """Text-derivable placement clearances filter the funded creative.

    Visual-only clearances (shoe colour, on-image address, live performer) need the media
    pixels; they are reported as a known ceiling rather than guessed.
    """
    expected = {
        "case_236": {("ad_13", "scope_1179"): 105.0},   # video required
        "case_625": {("ad_76", "scope_1375"): 128.0},   # Book Now required
        "case_103": {("ad_55", "scope_1115"): 108.0},   # Request a demo required
        "case_188": {("ad_34", "scope_1156"): 118.0},   # exactly one image
        "case_241": {("ad_211", "scope_1186"): 140.0},  # general edition, no finserv
        "case_455": {("ad_217", "scope_1301"): 120.0},  # Telugu body copy
        "case_639": {},                                 # full image locked, shows Sambhajinagar
        "case_513": {},                                 # matcha fails secondary, oolong excluded
        "case_588": {("ad_218", "scope_1353"): 125.0},  # all-black shoe required
        "case_237": {("ad_23", "scope_1181"): 135.0},   # silent graphic cut required
        "case_614": {("ad_21", "scope_1373"): 116.0},   # animated-only card excluded
        "case_93": {("ad_214", "scope_1108"): 155.0},   # dark device hero required
    }
    for cid, want in expected.items():
        got = alloc_map(BY_ID[cid])
        check(got == want, f"{cid}: expected {want}, got {got}")


# ---------------------------------------------------------------- Finding 4
def test_evaluator_catches_substantive_errors():
    """A mutated metric value must produce a substantive FAIL, not a silent PASS."""
    from evaluator import HEADER as EVAL_HEADER, evaluate
    tmp = pathlib.Path("/tmp/opencode/review_regressions")
    tmp.mkdir(parents=True, exist_ok=True)
    rows = [dict(r) for r in ROWS]
    target = next(r for r in rows if json.loads(r["decision_metrics_json"]))
    metrics = json.loads(target["decision_metrics_json"])
    metric = metrics[0]
    if metric["primary"].get("value") is not None:
        metric["primary"]["value"] = float(metric["primary"]["value"]) + 1
    else:
        metric["primary"]["status"] = "confirmed"
    target["decision_metrics_json"] = json.dumps(metrics)
    bad = tmp / "bad.csv"
    with open(bad, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=EVAL_HEADER, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    n_fail, _nr, _np, _loud = evaluate(output_path=str(bad), eval_dir=str(tmp / "eval"))
    check(n_fail > 0, f"evaluator missed a mutated metric (n_fail={n_fail})")


# ---------------------------------------------------------------- Finding 5
def test_ab_linkage_cutoff_refill():
    """Visible A/B comparisons for worst-case cases; refills excluded; no duplicated word."""
    for cid, comp in (("case_642", "ab-test_642"), ("case_643", "ab-test_643")):
        comps = json.loads(BY_ID[cid]["comparisons_json"])
        check(any(c.get("comparison_id") == comp for c in comps),
              f"{cid}: missing {comp} in comparisons")
    totals = ev.arm_totals("ab-test_52", ev.request("case_52"))
    check("delivery_623" not in totals["arm_02"]["deliveries"],
          f"arm_totals leaked refill: {totals['arm_02']['deliveries']}")
    for row in ROWS:
        for c in json.loads(row["comparisons_json"]):
            check("secondary secondary" not in (c.get("finding") or ""),
                  f"{row['case_id']}: duplicated 'secondary' in comparison finding")
            check("secondary secondary" not in row["rationale"],
                  f"{row['case_id']}: duplicated 'secondary' in rationale")


# ---------------------------------------------------------------- Finding 6
def test_proposed_isolation_and_feasibility():
    """Proposed tests must not copy confounded/completed varied text or contradict CTA."""
    prop01 = [c for c in json.loads(
        BY_ID["case_01"]["comparisons_json"] if "case_01" in BY_ID
        else _sample_row("case_01")["comparisons_json"]) if c["status"] == "proposed"]
    if prop01:
        varied = " ".join(prop01[0]["varied"]).lower()
        check("video attached versus text only" not in varied,
              f"case_01 proposed copies completed varied: {prop01[0]['varied']}")
    row32 = BY_ID.get("case_32") or _sample_row("case_32")
    prop32 = [c for c in json.loads(row32["comparisons_json"]) if c["status"] == "proposed"]
    if prop32:
        varied32 = " ".join(prop32[0]["varied"]).lower()
        check("composition and" not in varied32 and "flavor and" not in varied32,
              f"case_32 proposed copies confounded varied: {prop32[0]['varied']}")

    prop88 = [c for c in json.loads(BY_ID["case_88"]["comparisons_json"]) if c["status"] == "proposed"]
    if prop88:
        p = prop88[0]
        check(p.get("fits_budget") is False and p.get("fits_deadline") is True,
              f"case_88 fit flags: budget={p.get('fits_budget')} deadline={p.get('fits_deadline')}")
        rule = p.get("decision_rule", "").lower()
        check("too late" not in rule and "by 2026-01-31" not in rule,
              f"case_88 wrongly blames deadline: {p.get('decision_rule')}")

    prop433 = [c for c in json.loads(BY_ID["case_433"]["comparisons_json"]) if c["status"] == "proposed"]
    if prop433:
        varied = {v.lower() for v in prop433[0]["varied"]}
        held = {h.lower() for h in prop433[0]["held_fixed"]}
        check(not (varied & held), f"case_433 varied overlaps held_fixed: {varied & held}")


def _sample_row(cid):
    path = pathlib.Path(__file__).resolve().parent.parent / "dataset" / "sample_output.csv"
    for r in csv.DictReader(open(path, encoding="utf-8")):
        if r["case_id"] == cid:
            return r
    raise KeyError(cid)


# ---------------------------------------------------------------- Finding 7
def test_peer_benchmark_citation():
    """benchmark_peer cases cite the named past-campaign delivery in evidence_refs."""
    for cid, did in (("case_46", "delivery_1963"), ("case_57", "delivery_1967")):
        refs = json.loads(BY_ID[cid]["evidence_refs_json"])
        check(any(r["source_id"] == did for r in refs),
              f"{cid}: peer {did} not cited in evidence_refs")


# ---------------------------------------------------------------- runner
def main():
    tests = [
        ("Finding 1: block reservations", test_block_reservations),
        ("Finding 2: creative eligibility gates", test_creative_eligibility_gates),
        ("Finding 3: discrete fixed options", test_discrete_fixed_options),
        ("Finding 4: evaluator catches errors", test_evaluator_catches_substantive_errors),
        ("Finding 5: A/B linkage + refill", test_ab_linkage_cutoff_refill),
        ("Finding 6: proposed isolation/feasibility", test_proposed_isolation_and_feasibility),
        ("Finding 7: peer benchmark citation", test_peer_benchmark_citation),
    ]
    print("=" * 60)
    print("Review regression tests")
    for name, fn in tests:
        try:
            fn()
            print(f"  {name}: ran")
        except Exception as exc:  # noqa: BLE001
            FAILURES.append(f"{name} crashed: {exc}")
            print(f"  {name}: CRASH {exc}")
    print("=" * 60)
    print(f"CHECKS: {CHECKS}  FAILURES: {len(FAILURES)}")
    for f in FAILURES[:40]:
        print("  -", f)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
