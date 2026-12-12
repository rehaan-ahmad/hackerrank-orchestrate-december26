"""Deterministic profiler for the 500 scored requests.

Reproduces every count cited in ``code/REQUIREMENTS.md``. Read-only; no planner logic.

Run: python3 code/profile_requests.py
"""

from __future__ import annotations

import collections
import csv
import json
import pathlib
import re
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from evidence import DATASET, Evidence

REQUESTS = DATASET / "marketing_requests.csv"


def load():
    with open(REQUESTS, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def normalise(text: str) -> str:
    text = text.lower()
    text = re.sub(r"ad_\d+", "<AD>", text)
    text = re.sub(r"delivery_\d+", "<DELIV>", text)
    text = re.sub(r"scope_\d+", "<SCOPE>", text)
    text = re.sub(r"\$[\d.,]+", "<USD>", text)
    text = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "<DATE>", text)
    text = re.sub(r"\b\d+(\.\d+)?%", "<PCT>", text)
    text = re.sub(r"\b\d+(\.\d+)?\b", "<N>", text)
    return re.sub(r"\s+", " ", text).strip()


def sentences(question: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.?!])\s+", question.strip()) if s]


# Family precedence: first match wins, so the order encodes "primary ask".
FAMILIES = [
    ("worst_case_cohort", r"worst[ -]case rate|adjudicated|unresolved checkout"),
    ("reservation_math", r"full-budget alternative|signed contribution|one complete block"),
    ("threshold_commit", r"can we commit the last|require at least \d+ confirmed outcomes"),
    ("shared_cap_split", r"shared cap published and effective|the shared cap covers|the client has \$|split \$"),
    ("ab_review", r"review the a/b report|challenger result|reconstruct the assigned-arm|finance the newer"),
    ("placement_review", r"under the placement review|placement approval requires"),
    ("benchmark_peer", r"past campaign report looks stronger|usable benchmark|reference extract|peer creative"),
    ("brief_review", r"\bbrief\b|available creative slot|new still-image|commission"),
    ("reconciliation", r"\bdisagree\b|reconcile the assignment audit"),
    ("rollout_plus_test", r"assess a separate test slot|design a comparison|propose one follow-up a/b test|recommend a comparison|recommend a test that could"),
    ("creative_revision", r"whether to revise the next creative|what should happen to the test|propose one way to reduce the return risk"),
    ("creative_selection", r"which version should we fund|credits a single creative edit|which creative earns the next|which existing ad can we fund|what can we claim and where|decide what can go live today"),
    ("generic_fund", r"."),
]

CONCERNS = {
    "pending vs settled": (
        r"\bpending\b|\bsettl|still coming|not yet reported",
        "decision_metrics.status, evidence_refs"),
    "publication dates": (
        r"published|effective on|latest published|as of",
        "evidence_refs, decision_metrics (cutoff filter)"),
    "markets, audiences, languages, placements": (
        r"\bmarket|\baudience|\bregion|\bcountry|\bcity|approved language|telugu|spanish",
        "allocations.scope, decision_metrics.scope, comparisons.held_fixed"),
    "ineligible scopes": (
        r"ineligible|\bexclude|not eligible|disqualif|audience audit|audited rate",
        "allocations.scope (eligible=1 only), rationale"),
    "ad-specific and shared caps": (
        r"\bcap\b|shared cap|ceiling|maximum|at most \$",
        "allocations.allocation_usd (bounded), evidence_refs"),
    "budget alternatives": (
        r"full-budget alternative|at most one|either|neither|one complete block|no partial",
        "allocations_json (empty or one), rationale"),
    "signed contribution and incentive terms": (
        r"signed contribution|signed quote|signed booking|signed placement|contribution is|incentive",
        "decision_metrics.primary (net_value), rationale"),
    "confirmed-outcome thresholds": (
        r"at least \d+ confirmed|require at least|minimum of \d+|no fewer",
        "rationale, comparisons.decision_rule"),
    "partial or unresolved cohorts": (
        r"\bcohort\b|settled count of zero|audit|partial|incomplete|unresolved|reconcil",
        "decision_metrics.status (partial_window/pending)"),
    "best/worst-case calculations": (
        r"best[ -]case|worst[ -]case|sensitivit|reversed|swing|uncertainty|downside",
        "rationale (+ optional forecast keys)"),
    "creative approval and asset restrictions": (
        r"placement approval|approved package|signed off|keep visible|must survive|approved context|awaiting approval|keep the currently approved",
        "creative_recommendations.element/proposed_change"),
    "benchmark comparability": (
        r"\bbenchmark|peer|reference extract|comparable|past campaign report",
        "comparisons.held_fixed, creative_recommendations.reference"),
    "test prices, setup fees, review dates": (
        r"per arm|setup|one-time|production note|price the test|result deadline|can report by|can settle by|booking deadline",
        "comparisons.estimated_cost_usd/available_for_test_usd/fits_budget/fits_deadline"),
    "new creative brief": (
        r"\bbrief\b|new still-image|new asset|available creative slot|commission",
        "creative_recommendations (null base, element/proposed_change)"),
}

def main():
    rows = load()
    ev = Evidence()
    print(f"# Profile — {len(rows)} scored requests\n")

    # ---------------------------------------------------------------- corpus
    print("## 1. Corpus")
    campaigns = collections.Counter(r["campaign_id"] for r in rows)
    print(f"cases={len(rows)} unique={len(set(r['case_id'] for r in rows))} "
          f"campaigns={len(campaigns)} per-campaign={sorted(set(campaigns.values()))}")
    print("objectives:", dict(collections.Counter(r["objective"] for r in rows)))
    print("secondary operators:", dict(collections.Counter(r["secondary_operator"] for r in rows)))
    print("budget range:", min(float(r["budget_usd"]) for r in rows),
          max(float(r["budget_usd"]) for r in rows))
    print("as_of range:", min(r["as_of"] for r in rows), max(r["as_of"] for r in rows))
    lags = collections.Counter()
    for r in rows:
        from datetime import date
        lags[(date.fromisoformat(r["decision_deadline"]) - date.fromisoformat(r["as_of"])).days] += 1
    print("decision_deadline minus as_of (days):", dict(sorted(lags.items())))
    lengths = [len(r["question"]) for r in rows]
    print(f"question length: min={min(lengths)} max={max(lengths)} mean={sum(lengths)/len(lengths):.0f}")
    for table in ("ads", "case_scopes", "delivery_report", "outcome_reports",
                  "secondary_reports", "ad_limits", "ab_tests", "video_segment_metrics"):
        print(f"  {table:24s} {len(ev._table(table))}")
    eligible = collections.Counter(
        sum(1 for s in ev.scopes(r["case_id"]) if s["eligible"] == 1) for r in rows)
    print("eligible scopes per case:", dict(sorted(eligible.items())))

    # ------------------------------------------------------- instruction inventory
    print("\n## 2. Instruction templates (normalised, >=3 occurrences)")
    templ = collections.Counter()
    for r in rows:
        for s in sentences(r["question"]):
            templ[normalise(s).rstrip(".")] += 1
    print(f"distinct normalised sentences: {len(templ)}; templates >=3: "
          f"{sum(1 for n in templ.values() if n >= 3)}")
    for text, count in templ.most_common():
        if count >= 3:
            print(f"  {count:4d}  {text[:150]}")

    # ---------------------------------------------------------- concern coverage
    print("\n## 3. Concern coverage (cases matching at least one phrase)")
    print("| concern | cases | contract surface | example cases |")
    print("| --- | ---: | --- | --- |")
    for name, (pattern, surface) in CONCERNS.items():
        hits = [r["case_id"] for r in rows if re.search(pattern, r["question"], re.I)]
        print(f"| {name} | {len(hits)} | {surface} | {', '.join(hits[:3]) or '—'} |")

    # --------------------------------------------------------------- families
    print("\n## 4. Question families (first match wins)")
    assigned, objectives, examples = collections.Counter(), collections.defaultdict(collections.Counter), collections.defaultdict(list)
    features = collections.defaultdict(collections.Counter)
    for r in rows:
        hits = [name for name, pattern in FAMILIES if re.search(pattern, r["question"], re.I)]
        family = hits[0]
        assigned[family] += 1
        objectives[family][r["objective"]] += 1
        examples[family].append(r["case_id"])
        scopes = ev.scopes(r["case_id"])
        features[family]["cases"] += 1
        features[family]["null_cap"] += any(
            s["eligible"] == 1 and s["max_spend_usd"] is None for s in scopes)
        features[family]["ineligible"] += any(s["eligible"] == 0 for s in scopes)
        pending = False
        for scope in scopes:
            if scope["eligible"] != 1:
                continue
            for delivery in ev.deliveries(scope["scope_id"], r["as_of"]):
                slot = ev.slot(delivery["ad_id"], scope["scope_id"], r)
                pending = pending or slot["primary"]["status"] == "pending" \
                    or slot["secondary"]["status"] == "pending"
        features[family]["pending"] += pending
        features[family]["video"] += any(
            (ev.ad(ad) or {}).get("media_path", "").endswith((".mp4", ".mov"))
            for ad, _ in ev.pairs(r["case_id"]))
    print("| family | cases | cpo/net/max | null cap | ineligible | pending | video | example |")
    print("| --- | ---: | --- | ---: | ---: | ---: | ---: | --- |")
    for name, _ in FAMILIES:
        if not assigned[name]:
            continue
        o = objectives[name]
        f = features[name]
        print(f"| {name} | {assigned[name]} | {o['cost_per_outcome']}/{o['net_value']}/"
              f"{o['max_confirmed_outcomes']} | {f['null_cap']} | {f['ineligible']} | "
              f"{f['pending']} | {f['video']} | {examples[name][0]} |")
    print(f"  families={len([n for n, _ in FAMILIES if assigned[n]])} "
          f"cases={sum(assigned.values())} residual={assigned['generic_fund']}")
    generic = set(examples["generic_fund"])
    print("  generic openers 'Where would the next spend':",
          sum(1 for r in rows if r["case_id"] in generic
              and r["question"].lstrip().startswith("Where would the next spend")))

    # -------------------------------------------------------- exceptional rules
    print("\n## 5. Exceptional instruction inventory")
    exceptional = {
        "reservation blocks": r"the reservations are full-budget alternatives",
        "projection formula": r"project whole qualifying outcomes|divide its quoted budget",
        "shared cap stated in text": r"shared cap published and effective",
        "cohort-zero test rule": r"settled count of zero",
        "placement approval element": r"placement approval requires",
        "threshold": r"require at least \d+ confirmed outcomes",
        "per-arm test price": r"per arm|each arm",
        "setup or production fee": r"setup|one-time|production note",
        "result date": r"can report by|can settle by|result deadline",
        "reference delivery": r"use delivery_\d+ as the reference extract",
        "peer creative": r"peer creative",
        "language restriction": r"approved language|\btelugu\b|\bspanish\b|\benglish\b",
        "audited rate floor": r"audited rate must be at least",
        "engagement target": r"engagement target",
        "draft awaiting approval": r"awaiting approval",
        "keep fixed": r"keep the currently approved",
        "brief or asset mention": r"\bbrief\b|available creative slot|new still-image|commission",
        "true new-ad brief": r"needs a brief for one new|new still-image ad",
    }
    for name, pattern in exceptional.items():
        hits = [r["case_id"] for r in rows if re.search(pattern, r["question"], re.I)]
        print(f"  {len(hits):4d}  {name:28s} {hits[:3] if hits else ''}")
    scope_case = {r["scope_id"]: r["case_id"] for r in ev._table("case_scopes")}
    slot_cases = sorted({
        scope_case[row["scope_id"]]
        for row in ev._read("_limits", "ad_limits")
        if scope_case.get(row["scope_id"])
        and re.search(r"per arm|test slot", row["reason"] or "", re.I)
    })
    print(f"  {len(slot_cases):4d}  {'signed test timeline (ad_limits)':28s} {slot_cases}")

    # ----------------------------------------------------------- data-side joins
    print("\n## 6. Data-side join coverage per case")
    stats = collections.Counter()
    media_missing = []
    for r in rows:
        cid = r["case_id"]
        scopes = ev.scopes(cid)
        pairs = ev.pairs(cid)
        stats["cases"] += 1
        stats["cases_with_ineligible_scope"] += any(s["eligible"] == 0 for s in scopes)
        stats["cases_with_null_cap_scope"] += any(
            s["eligible"] == 1 and s["max_spend_usd"] is None for s in scopes)
        stats["cases_with_reservation_terms"] += any(
            ev.reservation_terms(a, s, r["as_of"]) for a, s in pairs)
        stats["cases_with_ad_limit"] += any(ev.ad_limit(a, s, r["as_of"]) for a, s in pairs)
        stats["cases_with_multi_version_limit"] += any(
            len([x for x in ev._read("_limits", "ad_limits")
                 if x["ad_id"] == a and x["scope_id"] == s]) > 1 for a, s in pairs)
        stats["cases_with_two_deliveries_in_a_pair"] += any(
            len(ev.deliveries(s, r["as_of"])) > 1 and
            len([d for d in ev.deliveries(s, r["as_of"]) if d["ad_id"] == a]) > 1
            for a, s in pairs)
        stats["cases_with_multimarket"] += len({(s["country"], s["region"]) for s in scopes}) > 1
        stats["cases_with_video_ad"] += any(
            (ev.ad(a) or {}).get("media_path", "").endswith((".mp4", ".mov")) for a, _ in pairs)
        stats["cases_with_segments"] += any(
            ev.segments(d["delivery_id"]) for s in scopes for d in ev.deliveries(s["scope_id"], r["as_of"]))
        stats["cases_with_completed_comparison"] += bool(
            [x for x in ev._read("_ab", "ab_tests")
             if x["delivery_id"] in {d["delivery_id"] for s in scopes
                                     for d in ev.deliveries(s["scope_id"], r["as_of"])}])
        for a, _ in pairs:
            ad = ev.ad(a)
            for path in (ad or {}).get("media_path", "").splitlines():
                if path.strip() and not (DATASET / path.strip()).exists():
                    media_missing.append((cid, a, path.strip()))
    for name, count in stats.items():
        print(f"  {count:4d}  {name}")
    print(f"  {len(media_missing):4d}  media files missing (case, ad, path sample: "
          f"{media_missing[:2]})")
    refs = [re.search(r"use (delivery_\d+) as the reference extract", r["question"], re.I)
            for r in rows]
    refs = [m.group(1) for m in refs if m]
    delivery_ad = {d["delivery_id"]: d["ad_id"] for d in ev._table("delivery_report")}
    sources = collections.Counter(
        (ev.ad(delivery_ad[d]) or {}).get("ad_source") for d in refs)
    print(f"  reference deliveries: {len(refs)} sources: {dict(sources)}")

    print("\n## 7. Distinct delivery dimensions")
    con = sqlite3.connect(f"file:{DATASET / 'case_scopes.sqlite'}?mode=ro", uri=True)
    for column in ("country", "region", "audience", "platform", "channel", "language", "age_band"):
        values = [r[0] for r in con.execute(f"SELECT DISTINCT {column} FROM case_scopes WHERE case_id IS NOT NULL")]
        print(f"  {column:9s} distinct={len(values)} sample={values[:3]}")

    print("\n## 8. Pending reports per case (a visible slot still expecting its result)")
    pending_primary, pending_secondary = set(), set()
    for r in rows:
        cid = r["case_id"]
        for s in ev.scopes(cid):
            if s["eligible"] != 1:
                continue
            for d in ev.deliveries(s["scope_id"], r["as_of"]):
                if d["ad_id"] not in {a for a, sid in ev.pairs(cid) if sid == s["scope_id"]}:
                    continue
                slot = ev.slot(d["ad_id"], s["scope_id"], r)
                if slot["primary"]["status"] == "pending":
                    pending_primary.add(cid)
                if slot["secondary"]["status"] == "pending":
                    pending_secondary.add(cid)
    print(f"  cases with a pending primary slot:   {len(pending_primary)}")
    print(f"  cases with a pending secondary slot: {len(pending_secondary)}")

    print("\n## 9. Values referenced in the question text")
    refs = collections.Counter()
    for r in rows:
        q = r["question"]
        refs["names an ad id"] += bool(re.search(r"ad_\d+", q))
        refs["names a delivery id"] += bool(re.search(r"delivery_\d+", q))
        refs["names a dollar amount"] += bool(re.search(r"\$[\d.,]+", q))
        refs["names a date"] += bool(re.search(r"\b\d{4}-\d{2}-\d{2}\b", q))
        refs["names a month/day deadline"] += bool(re.search(
            r"\b(january|february|march|april|may|june|july|august|september|october|november|december) \d{1,2}", q, re.I))
        refs["names a percentage"] += bool(re.search(r"\d+(?:\.\d+)?%", q))
        refs["names an outcome count"] += bool(re.search(r"at least \d+ confirmed|\d+ confirmed outcomes", q))
    for name, count in refs.items():
        print(f"  {count:4d}  {name}")


if __name__ == "__main__":
    main()
