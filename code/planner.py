"""Deterministic planner: evidence (code/evidence.py) + prose terms -> one output row per case.

No network, no randomness, no runtime model. Same input always produces the same row.
Rules: code/SPEC.md and code/DECISIONS.md. Validation: code/validate.py.
"""

from __future__ import annotations

import itertools
import json
import math
import re

from evidence import is_dashboard_export, latest_per_delivery
import terms


def _num(value, ndigits=2):
    rounded = round(float(value), ndigits)
    return int(rounded) if float(rounded).is_integer() else rounded


def _money(value: float) -> str:
    return f"{float(value):,.2f}".rstrip("0").rstrip(".") if float(value) % 1 else f"{float(value):,.0f}"


class Planner:
    def __init__(self, ev):
        self.ev = ev
        self._by_delivery = {d["delivery_id"]: d for d in ev._read("_deliveries", "delivery_report")}
        self._limit_reasons: dict[tuple, list[str]] = {}
        for row in ev._read("_limits", "ad_limits"):
            self._limit_reasons.setdefault((row["ad_id"], row["scope_id"]), []).append(row["reason"] or "")

    def _pair_reasons(self, pair_slots):
        return [reason for pair in pair_slots for reason in self._limit_reasons.get(pair, [])]

    # ------------------------------------------------------------ evidence helpers

    def _report_refs(self, req, pair_slots):
        """Newest visible outcome/secondary report ids per (pair, delivery); cutoff-filtered."""
        as_of = req["as_of"]
        outcomes = self.ev._read("_outcomes", "outcome_reports")
        secondary = self.ev._read("_secondary", "secondary_reports")
        refs = {}
        for (ad_id, scope_id), slot in pair_slots.items():
            ids = set(slot["deliveries"])
            o_rows = latest_per_delivery(
                r for r in outcomes
                if r["delivery_id"] in ids and r["stage"] == "outcome"
                and r["event"] == req["success_event"] and r["reported_on"] <= as_of
                and not is_dashboard_export(r))
            s_rows = latest_per_delivery(
                r for r in secondary
                if r["delivery_id"] in ids and r["metric"] == req["secondary_metric"]
                and r["reported_on"] <= as_of)
            refs[(ad_id, scope_id)] = (o_rows, s_rows)
        return refs

    def _limit_row(self, ad_id, scope_id, as_of):
        return self.ev.ad_limit(ad_id, scope_id, as_of)

    def _clearance_ok(self, ad_id, scope_id, as_of, question=""):
        """The visible placement clearance must not exclude this ad's served creative."""
        limit = self._limit_row(ad_id, scope_id, as_of)
        return terms.clearance_ok(limit["reason"] if limit else None, self.ev.ad(ad_id), question)

    def _segments_visible(self, delivery_ids, as_of):
        out = []
        for did in delivery_ids:
            for seg in self.ev.segments(did):
                if seg.get("reported_on") and seg["reported_on"] <= as_of:
                    out.append(seg)
        return out

    def _best_segment(self, ad_id, scope_id, as_of):
        deliveries = [d for d in self.ev.deliveries(scope_id, as_of) if d["ad_id"] == ad_id]
        segs = self._segments_visible([d["delivery_id"] for d in deliveries], as_of)
        if not segs:
            return None
        return max(segs, key=lambda s: (s["cta_clicks"], -s["segment_start_ms"]))

    # ------------------------------------------------------------ allocation core

    def _rank_key(self, req, slot):
        objective = req["objective"]
        value = slot["primary"]["value"]
        if objective == "cost_per_outcome":
            return (value if value is not None else math.inf,)
        if objective == "net_value":
            spend = slot["spend_usd"] or 0
            per_dollar = (value / spend) if (value is not None and spend) else -math.inf
            return (-per_dollar,)
        return (-(value or 0),)

    def _greedy(self, req, pair_slots, shared=None, threshold=None):
        budget = float(req["budget_usd"])
        candidates = []
        for (ad_id, scope_id), slot in pair_slots.items():
            if not slot.get("clearance_ok", True):
                continue
            if slot["primary"]["status"] != "confirmed":
                continue
            if slot["secondary"]["status"] != "confirmed" or slot["secondary"]["meets_limit"] is not True:
                continue
            if threshold is not None and (slot["qualifying_outcomes"] or 0) < threshold:
                continue
            candidates.append((self._rank_key(req, slot), ad_id, scope_id, slot))
        candidates.sort(key=lambda c: (c[0], c[1], c[2]))

        scope_left: dict[str, float] = {}
        shared_left = shared["cap_usd"] if shared else None
        remaining = budget
        allocations = []
        for _, ad_id, scope_id, slot in candidates:
            if remaining <= 1e-9:
                break
            bounds = [remaining]
            if slot["ad_limit_usd"] is not None:
                bounds.append(float(slot["ad_limit_usd"]))
            if slot["scope_cap_usd"] is not None:
                scope_left.setdefault(scope_id, float(slot["scope_cap_usd"]))
                bounds.append(scope_left[scope_id])
            if shared_left is not None and (not shared["ads"] or ad_id in shared["ads"]):
                bounds.append(shared_left)
            amount = round(min(bounds), 2)
            if amount <= 0:
                continue
            allocations.append({"ad_variant_id": ad_id, "scope": {"scope_id": scope_id},
                                "allocation_usd": _num(amount)})
            remaining = round(remaining - amount, 2)
            if scope_id in scope_left:
                scope_left[scope_id] = round(scope_left[scope_id] - amount, 2)
            if shared_left is not None and (not shared["ads"] or ad_id in shared["ads"]):
                shared_left = round(shared_left - amount, 2)
        return allocations, round(remaining, 2)

    def _reservation_candidates(self, req, pair_slots):
        """Full-block alternatives: floor(price/spend*outcomes) projected, signed contribution."""
        stated = self.ev.stated_contribution_terms(req["question"])
        incentive = float(req["incentive_cost_usd"] or 0)
        out = []
        for (ad_id, scope_id), slot in sorted(pair_slots.items()):
            if not slot.get("clearance_ok", True):
                continue
            term_row = self.ev.reservation_terms(ad_id, scope_id, req["as_of"])
            if term_row:
                price = float(term_row["price_usd"])
                contribution = float(term_row["contribution_per_order_usd"])
            elif ad_id in stated:
                price = float(req["budget_usd"])
                contribution = float(stated[ad_id])
            else:
                continue
            spend = slot["spend_usd"] or 0
            outcomes = slot["qualifying_outcomes"]
            if not spend or outcomes is None:
                continue
            projected = math.floor(price / spend * outcomes)
            net = round(projected * contribution - projected * incentive - price, 2)
            out.append({"ad_id": ad_id, "scope_id": scope_id, "price_usd": price,
                        "contribution": contribution, "incentive": incentive,
                        "projected": projected, "net": net, "slot": slot})
        return out

    def _block_outcome_candidates(self, req, pair_slots):
        """Indivisible full-block projection for max_confirmed_outcomes: floor(price/spend*outcomes)."""
        out = []
        for (ad_id, scope_id), slot in sorted(pair_slots.items()):
            if not slot.get("clearance_ok", True):
                continue
            limit = self._limit_row(ad_id, scope_id, req["as_of"])
            spend = slot["spend_usd"] or 0
            outcomes = slot["qualifying_outcomes"]
            if not limit or not spend or outcomes is None:
                continue
            price = float(limit["max_spend_usd"])
            out.append({
                "ad_id": ad_id, "scope_id": scope_id, "price_usd": price,
                "projected": math.floor(price / spend * outcomes),
                "secondary_ok": (slot["secondary"]["status"] == "confirmed"
                                 and slot["secondary"]["meets_limit"] is True),
            })
        return out

    def _worst_case_candidate(self, req, pair_slots, wc):
        """The pending-audit pair: delivery whose secondary row carries the fixed denominator."""
        as_of = req["as_of"]
        secondary = self.ev._read("_secondary", "secondary_reports")
        for (ad_id, scope_id), slot in sorted(pair_slots.items()):
            if not slot.get("clearance_ok", True):
                continue
            for did in slot["deliveries"]:
                for row in secondary:
                    if (row["delivery_id"] == did and row["metric"] == req["secondary_metric"]
                            and row["reported_on"] <= as_of and row["numerator"] is None
                            and row["denominator"] == wc["denominator"]):
                        best = round(wc["observed"] / wc["denominator"] * 100, 2)
                        worst = round((wc["observed"] + wc["unresolved"]) / wc["denominator"] * 100, 2)
                        limit = float(req["secondary_limit_pct"])
                        tolerable = int(limit * wc["denominator"] / 100) - wc["observed"]
                        tolerable = max(0, min(tolerable, wc["unresolved"]))
                        return {"ad_id": ad_id, "scope_id": scope_id, "best_pct": best,
                                "worst_pct": worst, "tolerated": tolerable,
                                "audit_report_id": row["report_id"], "slot": slot}
        return None

    def _fixed_option_plan(self, req, spec):
        """Enumerate non-overlapping fixed-option subsets under budget and secondary caps."""
        budget = float(req["budget_usd"])
        limit = float(req["secondary_limit_pct"])
        operator = req["secondary_operator"].strip()
        per_market = spec["per_market_limit_pct"]
        city_scope = {}
        for scope in self.ev.scopes(req["case_id"]):
            if scope["eligible"] == 1:
                city_scope[(scope["region"] or "").strip().lower()] = scope["scope_id"]

        def scope_for(component):
            return city_scope.get((component["city"] or "").strip().lower())

        names = list(spec["options"])
        best = None
        for size in range(len(names) + 1):
            for subset in itertools.combinations(names, size):
                components = [c for name in subset for c in spec["options"][name]["components"]]
                seen, usable = set(), True
                for component in components:
                    scope_id = scope_for(component)
                    if not scope_id or not self._clearance_ok(component["ad_id"], scope_id, req["as_of"], req["question"]):
                        usable = False
                        break
                    key = (component["ad_id"], scope_id)
                    if key in seen:  # bundle overlaps the standalone buys
                        usable = False
                        break
                    seen.add(key)
                if not usable:
                    continue
                spend = round(sum(c["spend_usd"] for c in components), 2)
                if spend > budget + 1e-9:
                    continue
                installs = sum(c.get("installs") or 0 for c in components)
                uninstalls = sum(c.get("uninstalls") or 0 for c in components)
                if installs:
                    rate = uninstalls / installs * 100
                    if operator == "<=" and rate > limit + 1e-9:
                        continue
                    if operator == ">=" and rate < limit - 1e-9:
                        continue
                if per_market is not None and any(
                        (c.get("installs") or 0)
                        and (c["uninstalls"] / c["installs"] * 100) > per_market + 1e-9
                        for c in components):
                    continue
                score = (sum(c["orders"] for c in components), -spend)
                if best is None or score > best[0]:
                    best = (score, components)

        allocations, forecasts = [], {}
        if best:
            for component in sorted(best[1], key=lambda c: (scope_for(c), c["ad_id"])):
                scope_id = scope_for(component)
                allocations.append({"ad_variant_id": component["ad_id"],
                                    "scope": {"scope_id": scope_id},
                                    "allocation_usd": _num(component["spend_usd"])})
                forecasts[(component["ad_id"], scope_id)] = {
                    "projected_orders": component["orders"],
                    "projected_installs": component.get("installs"),
                    "projected_uninstalls": component.get("uninstalls"),
                    "status": "projected"}
        unallocated = round(budget - sum(float(a["allocation_usd"]) for a in allocations), 2)
        return allocations, unallocated, forecasts

    # ------------------------------------------------------------ comparisons

    def _arm_summary(self, req, deliveries):
        by_id = self._by_delivery
        visible = [by_id[d] for d in deliveries if d in by_id
                   and by_id[d]["delivery_date"] <= req["as_of"]]
        spend, primary, secondary = self.ev._facts(visible, req)
        return {"deliveries": sorted(deliveries), "visible": len(visible),
                "spend_usd": spend, "qualifying_outcomes": primary.get("outcomes"),
                "primary_value": primary["value"], "primary_status": primary["status"],
                "secondary_value": secondary["value"], "secondary_status": secondary["status"],
                "secondary_numerator": secondary.get("numerator"),
                "secondary_denominator": secondary.get("denominator"),
                "secondary_meets": secondary["meets_limit"]}

    def _analyzed_comparisons(self, req, case_scope_ids):
        as_of = req["as_of"]
        by_delivery = self._by_delivery
        ab_rows = self.ev._read("_ab", "ab_tests")
        comp_ids = sorted({
            r["comparison_id"] for r in ab_rows
            if r["reported_on"] <= as_of
            and r["delivery_id"] in by_delivery
            and by_delivery[r["delivery_id"]]["scope_id"] in case_scope_ids
            and by_delivery[r["delivery_id"]]["delivery_date"] <= as_of})
        out = []
        for comp_id in comp_ids:
            rows = [r for r in ab_rows
                    if r["comparison_id"] == comp_id and r["reported_on"] <= as_of]
            arms: dict[str, list[str]] = {}
            refill_ids: list[str] = []
            for r in rows:
                arms.setdefault(r["arm_id"], [])
                if terms.is_refill(r["assignment_method"]):
                    refill_ids.append(r["delivery_id"])
                else:
                    arms[r["arm_id"]].append(r["delivery_id"])
            findings = []
            for arm_id in sorted(arms):
                s = self._arm_summary(req, arms[arm_id])
                if s["secondary_status"] == "confirmed":
                    sec = (f"{s['secondary_value']}% ({s['secondary_numerator']}/"
                           f"{s['secondary_denominator']}), "
                           f"{'meets' if s['secondary_meets'] else 'misses'} the "
                           f"{req['secondary_operator']} {req['secondary_limit_pct']}% limit")
                elif s["secondary_status"] == "pending":
                    sec = "pending"
                else:
                    sec = "unavailable"
                prim = (f"${_money(s['primary_value'])}"
                        if s["primary_value"] is not None else s["primary_status"])
                findings.append(
                    f"{arm_id}: ${_money(s['spend_usd'])} spend, "
                    f"{s['qualifying_outcomes']} qualifying outcomes, {prim}; secondary {sec}")
            finding = "; ".join(findings) + "."
            if refill_ids:
                finding += (f" Refill deliveries {', '.join(sorted(refill_ids))} are recorded "
                            f"separately from the assigned panel and are excluded from credited "
                            f"arm totals.")
            treatment = next((r for r in rows if r["arm_id"] == sorted(arms)[-1]
                              and not terms.is_refill(r["assignment_method"])), rows[0])
            varied_text = rows[0]["changed_element"].strip()
            held_raw = re.sub(r"\s+", " ", rows[0]["held_fixed"]).strip()
            held = [p.strip(" .") for p in held_raw.split(",") if p.strip()]
            held = [re.sub(r"^Design controls and observed settings:\s*", "", h) for h in held]
            out.append({
                "status": "analyzed", "comparison_id": comp_id,
                "arms": sorted(arms),
                "varied": [varied_text],
                "held_fixed": held or [held_raw],
                "finding": finding,
                "_refill_ids": refill_ids,
            })
        return out

    def _proposed_comparison(self, req, family, pair_slots, allocations, analyzed, wc_note=None):
        question = req["question"]
        budget = float(req["budget_usd"])
        allocated = sum(float(a["allocation_usd"]) for a in allocations)
        available = round(budget - allocated, 2)
        trigger = (
            family == "rollout_plus_test"
            or re.search(r"propose one follow-up a/b test|design a comparison|"
                         r"assess a separate test slot|recommend a comparison|"
                         r"recommend a test that could|propose a clean|give a clean comparison|"
                         r"price the test|run a .*test|a/b design|test slot|both arms can (?:report|settle)|"
                         r"propos\w*[^.]{0,90}\btest\b|recommend[^.]{0,90}\btest\b|"
                         r"controlled test|testable sentence|for a future test|specify a follow-up|"
                         r"sketch the[^.]{0,60}\btest\b|draft a[^.]{0,40}\btest\b",
                         question, re.I)
            or (family in ("ab_review", "reconciliation")
                and any(c["_refill_ids"] for c in analyzed)))
        # Signed slots in the clearances always warrant a priced proposed test.
        reasons_pre = self._pair_reasons(pair_slots)
        if terms.signed_slots(reasons_pre, req["as_of"]):
            trigger = True
        if terms.test_price(question):
            trigger = True
        # Cohort-zero gate: propose only when the named ad's settled outcomes are zero.
        cohort_ad = terms.cohort_zero_ad(question)
        if cohort_ad:
            vals = [s["qualifying_outcomes"] for (a, _), s in pair_slots.items() if a == cohort_ad]
            trigger = bool(vals) and any(v == 0 for v in vals)
        if not trigger:
            return None

        # Varied element: this case's own drafted change, else a keyword from this question.
        # A completed test's changed element is never copied here: its confounds are not the
        # proposed single edit (review Finding 6).
        varied = terms.draft_question(question)
        if not varied:
            for label, pat in (("opening scene", r"opening"),
                               ("caption wording", r"caption|headline|line of copy"),
                               ("call to action", r"\bcta\b|call to action"),
                               ("image", r"\bimage\b|still"),
                               ("cup count", r"\bcups?\b|framing"),
                               ("offer wording", r"offer")):
                if re.search(pat, question, re.I):
                    varied = label
                    break
        varied = varied or "creative element under test"

        held_fixed = terms.keep_fixed_list(question) or \
            ["audience", "placement", "offer", "copy", "call to action"]
        # The varied element cannot also be held fixed (a request may ask to keep the CTA).
        held_fixed = [h for h in held_fixed if h.lower() != varied.lower()]
        objective = req["objective"]
        if objective == "cost_per_outcome":
            win = "lowers cost per qualifying outcome"
        elif objective == "max_confirmed_outcomes":
            win = "produces more confirmed qualifying outcomes"
        else:
            win = "produces higher net value per spend dollar"
        decision_rule = (f"Switch to the proposed arm only if it {win} after both arms settle "
                         f"and the {req['secondary_metric']} stays {req['secondary_operator']} "
                         f"{req['secondary_limit_pct']}%; otherwise keep the current creative.")

        comp = {"status": "proposed", "comparison_id": None,
                "arms": ["current creative", "proposed creative"],
                "varied": [varied], "held_fixed": held_fixed,
                "decision_rule": decision_rule}

        # Signed test slots from ad-limit clearances (explicit start/recipients/review days).
        reasons = reasons_pre
        slots = terms.signed_slots(reasons, req["as_of"])
        deadline = terms.stated_result_deadline(question, req["as_of"])
        if slots:
            def feasible(slot):
                return (slot["available_per_arm"] >= slot["required_per_arm"]
                        and slot["estimated_cost_usd"] <= available + 1e-9
                        and (deadline is None or slot["result_date"] <= deadline))
            feasible_slots = [s for s in slots if feasible(s)]
            chosen = (max(feasible_slots, key=lambda s: s["required_per_arm"])
                      if feasible_slots else max(slots, key=lambda s: s["required_per_arm"]))
            comp["arms"] = ["current creative", f"proposed creative ({chosen['name']})"]
            comp["estimated_cost_usd"] = _num(chosen["estimated_cost_usd"])
            comp["available_for_test_usd"] = _num(available)
            comp["fits_budget"] = bool(chosen["estimated_cost_usd"] <= available + 1e-9)
            comp["sample_size_per_arm"] = chosen["required_per_arm"]
            if deadline is not None:
                comp["fits_deadline"] = bool(chosen["result_date"] <= deadline)
                comp["result_date"] = chosen["result_date"].isoformat()
            if not feasible_slots:
                # Distinguish a deadline miss from a budget miss.
                if deadline is not None and any(s["result_date"] > deadline for s in slots):
                    comp["decision_rule"] += (
                        f" No signed slot produces a result by {deadline.isoformat()}: the "
                        f"inventory or timing in the signed clearance must change first.")
                elif available + 1e-9 < min(s["estimated_cost_usd"] for s in slots):
                    comp["decision_rule"] += (
                        f" The signed slots cost more than the ${_money(available)} left after "
                        f"rollout, so the test cannot be booked on this budget.")
            return comp

        price = terms.test_price(question)
        if price:
            estimated = round(2 * price["per_arm_usd"] + price["setup_usd"], 2)
            comp["estimated_cost_usd"] = _num(estimated)
            comp["available_for_test_usd"] = _num(available)
            comp["fits_budget"] = bool(estimated <= available + 1e-9)
        return comp

    # ------------------------------------------------------------ creative

    def _creative(self, req, family, pair_slots, allocations, analyzed):
        question = req["question"]
        as_of = req["as_of"]
        funded = [(a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocations]
        best_pair = funded[0] if funded else None
        if best_pair is None and pair_slots:
            ranked = sorted(pair_slots.items(),
                            key=lambda kv: (self._rank_key(req, kv[1]), kv[0][0], kv[0][1]))
            confirmed = [kv for kv in ranked if kv[1]["primary"]["status"] == "confirmed"]
            best_pair = confirmed[0][0] if confirmed else sorted(pair_slots)[0]

        # True new-creative brief (null base variant).
        if terms.new_creative_requested(question):
            return [{"ad_variant_id": None, "element": "new still image",
                     "proposed_change": ("Create one new still-image ad for the named market: "
                                         "show the featured product in use for the named audience, "
                                         "headline the eligible outcome in plain words, and end "
                                         "with a single call to action to complete it.")}]

        # Placement approval: keep the required element visible.
        element_req = terms.placement_element(question)
        if element_req and best_pair:
            return [{"ad_variant_id": best_pair[0], "element": element_req,
                     "proposed_change": f"Keep {element_req} visible in the shipped creative."}]

        # Cohort-zero follow-up test on the named ad.
        cohort_ad = terms.cohort_zero_ad(question)
        if cohort_ad:
            vals = [s for (a, _), s in pair_slots.items() if a == cohort_ad]
            if vals and vals[0]["qualifying_outcomes"] == 0:
                draft = terms.draft_question(question) or "the draft creative change"
                return [{"ad_variant_id": cohort_ad, "element": "draft creative change",
                         "proposed_change": f"Run a follow-up test of the draft: {draft}"}]

        # Brief review: reconcile served cut with the brief, test the completed change next.
        # Requires an actual completed test; a bare "lead brief" mention is not a creative review.
        if family == "brief_review" and best_pair and analyzed:
            varied = analyzed[0]["varied"][0] if analyzed else "the served creative cut"
            seg = self._best_segment(*best_pair, as_of)
            rec = {"ad_variant_id": best_pair[0], "element": "served creative cut",
                   "proposed_change": (f"Reconcile the served cut with the current brief; next, "
                                       f"test only this change: {varied}")}
            if seg:
                rec["reference"] = seg["citation"]
                rec["_segment_id"] = seg["segment_report_id"]
                rec["_segment_clicks"] = seg["cta_clicks"]
            return [rec]

        # Timestamp-led opening recommendation (engagement suggests; outcomes decide funding).
        if re.search(r"cite the specific timestamp|what can go live today|test with a timestamp|"
                     r"opening-shot|single opening-shot test|opening edit|give its timestamp",
                     question, re.I) and best_pair:
            seg = self._best_segment(*best_pair, as_of)
            if seg:
                element = "video opening" if seg["segment_start_ms"] == 0 else "video segment"
                return [{"ad_variant_id": best_pair[0], "element": element,
                         "proposed_change": (f"Open with the segment at {seg['citation']} "
                                             f"({seg['cta_clicks']} CTA clicks in its delivery); "
                                             f"judge the edit on qualifying outcomes and the "
                                             f"secondary limit, not clicks alone."),
                         "reference": seg["citation"],
                         "_segment_id": seg["segment_report_id"],
                         "_segment_clicks": seg["cta_clicks"]}]

        # Approved-language restriction on the next test.
        if re.search(r"approved language", question, re.I) and best_pair:
            varied = analyzed[0]["varied"][0] if analyzed else "the creative element"
            return [{"ad_variant_id": best_pair[0], "element": "copy language",
                     "proposed_change": (f"Keep the next test inside the approved language and "
                                         f"vary only: {varied}")}]

        # Explicit sentence-level copy test on the funded creative.
        if best_pair and re.search(r"testable sentence|delivery-message test|second sentence|"
                                   r"verification instruction|sentence about", question, re.I):
            return [{"ad_variant_id": best_pair[0], "element": "copy",
                     "proposed_change": ("Test one sentence-level copy change on the current "
                                         "creative, holding the audience, placement, offer, image, "
                                         "and CTA fixed.")}]
        return []

    # ------------------------------------------------------------ main entry

    def plan(self, req):
        ev = self.ev
        family = terms.classify_family(req["question"])
        budget = float(req["budget_usd"])
        as_of = req["as_of"]

        scopes = ev.scopes(req["case_id"])
        eligible_scopes = [s for s in scopes if s["eligible"] == 1]
        pair_slots = {}
        for ad_id, scope_id in ev.pairs(req["case_id"]):
            scope = ev.scope(scope_id)
            if not scope or scope["eligible"] != 1:
                continue
            slot = ev.slot(ad_id, scope_id, req)
            if slot["deliveries"]:
                slot["clearance_ok"] = self._clearance_ok(ad_id, scope_id, as_of, req["question"])
                pair_slots[(ad_id, scope_id)] = slot
        report_refs = self._report_refs(req, pair_slots)

        rules = [f"family:{family}"]
        forecasts: dict[tuple, dict] = {}
        wc_info = None
        if family == "reservation_math" and req["objective"] == "max_confirmed_outcomes":
            rules.append("reservation:max-outcomes-full-block-projection")
            cands = self._block_outcome_candidates(req, pair_slots)
            for c in cands:
                forecasts[(c["ad_id"], c["scope_id"])] = {
                    "reservation_price_usd": _num(c["price_usd"]),
                    "projected_outcomes": c["projected"],
                    "status": "projected"}
            usable = [c for c in cands
                      if c["secondary_ok"] and c["price_usd"] <= budget + 1e-9]
            allocations = []
            if usable:
                winner = min(usable, key=lambda c: (-c["projected"], c["ad_id"], c["scope_id"]))
                allocations = [{"ad_variant_id": winner["ad_id"],
                                "scope": {"scope_id": winner["scope_id"]},
                                "allocation_usd": _num(winner["price_usd"])}]
                rules.append(f"reservation:winner={winner['ad_id']} "
                             f"projected={winner['projected']}")
            unallocated = round(budget - sum(float(a["allocation_usd"]) for a in allocations), 2)
        elif family == "reservation_math":
            rules.append("reservation:project-floor-at-most-one-positive-net")
            cands = self._reservation_candidates(req, pair_slots)
            for c in cands:
                forecasts[(c["ad_id"], c["scope_id"])] = {
                    "reservation_price_usd": _num(c["price_usd"]),
                    "contribution_per_order_usd": _num(c["contribution"]),
                    "incentive_per_order_usd": _num(c["incentive"]),
                    "projected_outcomes": c["projected"],
                    "projected_net_value_usd": _num(c["net"]),
                    "status": "projected"}
            usable = [c for c in cands
                      if c["net"] > 0
                      and c["slot"]["secondary"]["status"] == "confirmed"
                      and c["slot"]["secondary"]["meets_limit"] is True
                      and c["price_usd"] <= budget + 1e-9]
            allocations = []
            if usable:
                winner = max(usable, key=lambda c: (c["net"], c["ad_id"], c["scope_id"]))
                allocations = [{"ad_variant_id": winner["ad_id"],
                                "scope": {"scope_id": winner["scope_id"]},
                                "allocation_usd": _num(winner["price_usd"])}]
                rules.append(f"reservation:winner={winner['ad_id']} net=${_money(winner['net'])}")
            unallocated = round(budget - sum(float(a["allocation_usd"]) for a in allocations), 2)
        elif family == "fixed_booking_options":
            rules.append("fixed-options:enumerate-nonoverlapping-subsets")
            spec = terms.fixed_booking_options(req["question"])
            allocations, unallocated, forecasts = self._fixed_option_plan(req, spec)
        elif family == "worst_case_cohort":
            rules.append("worst-case:unresolved-cohort")
            wc = terms.worst_case(req["question"])
            cand = self._worst_case_candidate(req, pair_slots, wc) if wc else None
            allocations = []
            if cand and wc:
                wc_info = cand
                forecasts[(cand["ad_id"], cand["scope_id"])] = {
                    "best_case_pct": cand["best_pct"], "worst_case_pct": cand["worst_pct"],
                    "tolerated_additional_misroutes": cand["tolerated"],
                    "status": "projected"}
                limit = float(req["secondary_limit_pct"])
                meets = cand["worst_pct"] <= limit + 1e-9 if req["secondary_operator"] == "<=" \
                    else cand["worst_pct"] >= limit - 1e-9
                slot = cand["slot"]
                if meets and slot["primary"]["status"] == "confirmed":
                    bounds = [budget]
                    if slot["ad_limit_usd"] is not None:
                        bounds.append(float(slot["ad_limit_usd"]))
                    if slot["scope_cap_usd"] is not None:
                        bounds.append(float(slot["scope_cap_usd"]))
                    amount = round(min(bounds), 2)
                    if amount > 0:
                        allocations = [{"ad_variant_id": cand["ad_id"],
                                        "scope": {"scope_id": cand["scope_id"]},
                                        "allocation_usd": _num(amount)}]
            unallocated = round(budget - sum(float(a["allocation_usd"]) for a in allocations), 2)
        else:
            threshold = terms.outcome_threshold(req["question"]) if family == "threshold_commit" else None
            shared = terms.shared_cap(req["question"], as_of) if family == "shared_cap_split" else None
            if threshold:
                rules.append(f"threshold:>{threshold} confirmed outcomes")
            if shared:
                rules.append(f"shared-cap:${_money(shared['cap_usd'])} effective {shared['effective_on']}")
            allocations, unallocated = self._greedy(req, pair_slots, shared=shared, threshold=threshold)

        # Decision metrics for every eligible pair with visible evidence.
        metrics = []
        for (ad_id, scope_id), slot in sorted(pair_slots.items()):
            obj = {"ad_variant_id": ad_id, "scope": {"scope_id": scope_id}}
            if slot["qualifying_outcomes"] is not None and slot["spend_usd"] is not None:
                obj["spend_usd"] = _num(slot["spend_usd"])
                obj["qualifying_outcomes"] = slot["qualifying_outcomes"]
            obj["primary"] = slot["primary"]
            secondary = {k: v for k, v in slot["secondary"].items()
                         if k not in ("numerator", "denominator")}
            obj["secondary"] = secondary
            if (ad_id, scope_id) in forecasts:
                obj["forecast"] = forecasts[(ad_id, scope_id)]
            metrics.append(obj)

        case_scope_ids = {s["scope_id"] for s in scopes}
        analyzed = self._analyzed_comparisons(req, case_scope_ids) \
            if family not in ("reservation_math", "fixed_booking_options") else []
        proposed = self._proposed_comparison(req, family, pair_slots, allocations, analyzed)
        comparisons = []
        for c in analyzed:
            comparisons.append({k: v for k, v in c.items() if not k.startswith("_")})
        if proposed:
            comparisons.append(proposed)

        creative = self._creative(req, family, pair_slots, allocations, analyzed)

        # Evidence refs: case, scopes, newest reports, binding limits, deliveries, comparisons.
        refs: list[dict] = []
        seen: set[str] = set()

        def add(source_id, detail):
            if source_id and source_id not in seen:
                seen.add(source_id)
                refs.append({"source_id": source_id, "detail": detail})

        add(req["case_id"],
            f"{req['objective']} objective; ${ _money(budget)} budget; cutoff {as_of}; "
            f"{req['secondary_metric']} {req['secondary_operator']} {req['secondary_limit_pct']}%")
        for scope in eligible_scopes:
            cap = scope["max_spend_usd"]
            add(scope["scope_id"],
                f"Eligible {scope['country']}/{scope['region']} scope; "
                f"{'no scope cap (NULL)' if cap is None else f'scope cap ${_money(cap)}'}")
        if family == "benchmark_peer":
            for did in re.findall(r"delivery_\d+", req["question"]):
                peer = next((d for d in ev._read("_deliveries", "delivery_report")
                             if d["delivery_id"] == did), None)
                if peer:
                    add(did, f"peer benchmark extract: {peer['ad_id']} in {peer['scope_id']} "
                             f"ran {peer['delivery_date']}; compare goal, audience, and window "
                             f"before treating its rate as a fair benchmark")
        funded_pairs = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocations}
        for (ad_id, scope_id), slot in sorted(pair_slots.items()):
            o_rows, s_rows = report_refs[(ad_id, scope_id)]
            for r in o_rows:
                add(r["report_id"],
                    f"{ad_id}/{scope_id}: {r['count']} qualifying outcomes reported {r['reported_on']}")
            for r in s_rows:
                if r["numerator"] is None:
                    add(r["report_id"],
                        f"{ad_id}/{scope_id}: secondary pending (settles {r.get('settles_on')})")
                else:
                    add(r["report_id"],
                        f"{ad_id}/{scope_id}: secondary {r['numerator']}/{r['denominator']} "
                        f"reported {r['reported_on']}")
            if (ad_id, scope_id) in funded_pairs:
                limit = self._limit_row(ad_id, scope_id, as_of)
                if limit:
                    add(limit["limit_id"],
                        f"{ad_id}/{scope_id} ad limit ${_money(limit['max_spend_usd'])} "
                        f"effective {limit['effective_on']}")
                for did in slot["deliveries"]:
                    d = next(x for x in ev._read("_deliveries", "delivery_report")
                             if x["delivery_id"] == did)
                    add(did, f"{ad_id} ran {d['delivery_date']}; spend ${_money(d['spend_usd'])}")
        for c in comparisons:
            if c["status"] == "analyzed":
                add(c["comparison_id"], "completed comparison arms as assigned")
        for rec in creative:
            seg_id = rec.pop("_segment_id", None)
            rec.pop("_segment_clicks", None)
            if seg_id:
                add(seg_id, f"segment cited in creative recommendation ({rec.get('reference')})")
            if rec.get("ad_variant_id"):
                add(rec["ad_variant_id"], "creative recommendation base variant")
        if wc_info:
            add(wc_info["audit_report_id"],
                f"pending audit row fixes denominator {wc_info['slot']['secondary'].get('denominator')}")

        rationale = self._rationale(req, family, allocations, unallocated, pair_slots,
                                    forecasts, wc_info, proposed, threshold_note=family == "threshold_commit")

        row = {
            "case_id": req["case_id"],
            "allocations_json": json.dumps(allocations, separators=(",", ":"), ensure_ascii=False),
            "unallocated_budget_usd": _num(unallocated),
            "decision_metrics_json": json.dumps(metrics, separators=(",", ":"), ensure_ascii=False),
            "creative_recommendations_json": json.dumps(creative, separators=(",", ":"), ensure_ascii=False),
            "comparisons_json": json.dumps(comparisons, separators=(",", ":"), ensure_ascii=False),
            "evidence_refs_json": json.dumps(refs, separators=(",", ":"), ensure_ascii=False),
            "rationale": rationale,
        }
        trace = {
            "case_id": req["case_id"], "family": family, "as_of": as_of,
            "rules_applied": rules,
            "evidence_retrieved": {
                "scopes": sorted(s["scope_id"] for s in eligible_scopes),
                "pairs_evaluated": [f"{a}/{s}" for a, s in sorted(pair_slots)],
                "report_ids": sorted(seen),
                "comparisons": [c["comparison_id"] for c in comparisons if c["status"] == "analyzed"],
            },
            "decision": {
                "allocations": allocations, "unallocated_budget_usd": _num(unallocated),
                "proposed_test": bool(proposed),
                "creative_recommendations": len(creative),
            },
        }
        return row, trace

    # ------------------------------------------------------------ rationale

    def _rationale(self, req, family, allocations, unallocated, pair_slots, forecasts, wc_info,
                   proposed, threshold_note=False):
        budget = float(req["budget_usd"])
        parts = []
        if allocations:
            desc = ", ".join(f"{a['ad_variant_id']} in {a['scope']['scope_id']} "
                             f"(${_money(a['allocation_usd'])})" for a in allocations)
            parts.append(f"Fund {desc} toward {req['objective']}.")
        else:
            parts.append(f"Hold the ${ _money(budget)} budget unallocated for {req['objective']}: "
                         f"no eligible pair has confirmed qualifying evidence within the limit.")
        # Secondary sentence from the best funded (or best confirmed) pair.
        chosen = None
        for a in allocations:
            chosen = pair_slots.get((a["ad_variant_id"], a["scope"]["scope_id"]))
            if chosen:
                break
        if chosen is None:
            confirmed = [s for s in pair_slots.values()
                         if s["secondary"]["status"] == "confirmed"]
            chosen = confirmed[0] if confirmed else None
        if chosen is not None and chosen["secondary"]["status"] == "confirmed":
            sec = chosen["secondary"]
            verdict = "within" if sec["meets_limit"] else "outside"
            parts.append(f"The {sec['name']} rate is {sec['value']}% ({sec['numerator']}/"
                         f"{sec['denominator']}), {verdict} the {sec['operator']} "
                         f"{_money(sec['limit'])}% limit.")
        else:
            parts.append(f"The {req['secondary_metric']} limit is "
                         f"{req['secondary_operator']} {req['secondary_limit_pct']}% and no "
                         f"funded pair relies on unconfirmed secondary evidence.")
        parts.append(f"${_money(unallocated)} of the ${ _money(budget)} budget remains "
                     f"unallocated after rollout caps.")
        if threshold_note:
            n = terms.outcome_threshold(req["question"])
            if n:
                parts.append(f"Only pairs with at least {n} confirmed outcomes were funded.")
        if family == "reservation_math" and forecasts:
            if any("projected_net_value_usd" in f for f in forecasts.values()):
                best = max(forecasts.values(), key=lambda f: f["projected_net_value_usd"])
                parts.append(f"Full-block projection: best net "
                             f"${_money(best['projected_net_value_usd'])} on "
                             f"{best['projected_outcomes']} projected outcomes.")
            else:
                best = max(forecasts.values(), key=lambda f: f["projected_outcomes"])
                parts.append(f"Full-block projection: best block yields "
                             f"{best['projected_outcomes']} confirmed outcomes at the signed price.")
        if wc_info:
            parts.append(f"Worst-case misrouting is {wc_info['worst_pct']}% (best "
                         f"{wc_info['best_pct']}%) against the "
                         f"{req['secondary_limit_pct']}% limit with "
                         f"{wc_info['tolerated']} tolerated additional misroutes.")
        if proposed and "estimated_cost_usd" in proposed:
            parts.append(f"The proposed test costs ${_money(proposed['estimated_cost_usd'])} "
                         f"against ${_money(proposed['available_for_test_usd'])} available after "
                         f"rollout ({'fits' if proposed.get('fits_budget') else 'does not fit'}).")
            if proposed.get("fits_deadline") is False:
                result = proposed.get("result_date", "after the stated date")
                parts.append(f"Its result would land on {result}, too late for the stated "
                             f"result date, so the test cannot decide today's plan.")
        return " ".join(parts)
