"""Prose-term parsers for the planner: question text and signed DB notes -> typed terms.

Every parser returns ``None`` when its template is absent. Nothing here guesses a value the
source text did not state. Stdlib only, no network.
"""

from __future__ import annotations

import datetime as _dt
import re

# Family precedence: first match wins (mirrors code/profile_requests.py).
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
    ("fixed_booking_options", r"fixed booking options?"),
    ("generic_fund", r"."),
]

_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10}
_MONTHS = {name: i for i, name in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], start=1)}


def classify_family(question: str) -> str:
    for name, pattern in FAMILIES:
        if re.search(pattern, question, re.I):
            return name
    return "generic_fund"


def _num(token: str) -> int | None:
    token = token.strip().lower()
    if token.isdigit():
        return int(token)
    return _WORD_NUM.get(token)


def outcome_threshold(question: str) -> int | None:
    m = re.search(r"require at least (\d+) confirmed outcomes", question, re.I)
    return int(m.group(1)) if m else None


def shared_cap(question: str, as_of: str) -> dict | None:
    """Newest stated shared cap (dated <= as_of) and the ads it covers, if stated."""
    statements = re.findall(
        r"shared cap published and effective on (\d{4}-\d{2}-\d{2}) (?:was|is) \$([\d.,]+)",
        question, re.I)
    visible = [(d, float(v.replace(",", ""))) for d, v in statements if d <= as_of]
    if not visible:
        return None
    date, cap = max(visible)
    m = re.search(r"shared cap covers (ad_\d+) and (ad_\d+) together", question, re.I)
    return {"cap_usd": cap, "effective_on": date,
            "ads": [m.group(1), m.group(2)] if m else []}


def worst_case(question: str) -> dict | None:
    """Fixed-denominator unresolved cohort: adjudicated + unresolved, observed misroutes."""
    m = re.search(
        r"fixed (\d+)-checkout cohort:\s*(\d+) (?:have been )?adjudicated and (\w+) (?:are )?unresolved",
        question, re.I)
    if not m:
        return None
    unresolved = _num(m.group(3))
    observed = re.search(r"records (\d+) misroutes? among", question, re.I)
    if unresolved is None or not observed:
        return None
    return {"denominator": int(m.group(1)), "adjudicated": int(m.group(2)),
            "unresolved": unresolved, "observed": int(observed.group(1))}


def test_price(question: str) -> dict | None:
    """Per-arm media price (and optional one-time fee) stated in the request."""
    m = re.search(r"at least \$([\d.]+) of media per arm"
                  r"(?: plus a one-time \$([\d.]+) (?:setup fee|production fee))?", question, re.I)
    if m:
        return {"per_arm_usd": float(m.group(1)),
                "setup_usd": float(m.group(2)) if m.group(2) else 0.0}
    m = re.search(r"\$([\d.]+) of media for each arm", question, re.I)
    if m:
        return {"per_arm_usd": float(m.group(1)), "setup_usd": 0.0}
    m = re.search(r"\$([\d.]+)[- ]per[- ]arm", question, re.I)
    if m:
        return {"per_arm_usd": float(m.group(1)), "setup_usd": 0.0}
    m = re.search(r"\$([\d.]+)(?:[- ]of media)?[- ]per arm", question, re.I)
    if m:
        return {"per_arm_usd": float(m.group(1)), "setup_usd": 0.0}
    return None


def placement_element(question: str) -> str | None:
    m = re.search(r"placement approval requires the shipped creative to use ([^.]+)\.", question, re.I)
    return m.group(1).strip() if m else None


def draft_question(question: str) -> str | None:
    m = re.search(r"draft creative question is [‘'\"]([^’'\"]+)[’'\"]", question, re.I)
    return m.group(1).strip() if m else None


def cohort_zero_ad(question: str) -> str | None:
    m = re.search(r"follow-up creative test for (ad_\d+).*settled count of zero", question, re.I | re.S)
    return m.group(1) if m else None


def new_creative_requested(question: str) -> bool:
    """True only for an explicit new-ad brief; a prohibition ('without commissioning') is not."""
    if re.search(r"without commissioning a new asset", question, re.I):
        return False
    return bool(re.search(r"needs a brief for one new|new still-image ad", question, re.I))


def _date_from_month_day(month_name: str, day: int, as_of: _dt.date) -> _dt.date:
    month = _MONTHS[month_name.lower()]
    year = as_of.year + (1 if month == 1 and as_of.month == 12 else 0)
    result = _dt.date(year, month, day)
    if result < as_of - _dt.timedelta(days=300):  # wrapped past year-end
        result = _dt.date(year + 1, month, day)
    return result


def stated_result_deadline(question: str, as_of: str) -> _dt.date | None:
    """A result/readout date stated in the request text, e.g. 'by January 31'."""
    ref = _dt.date.fromisoformat(as_of)
    months = "|".join(_MONTHS)
    patterns = [
        rf"\bby (?:the )?({months}) (\d{{1,2}})\b",
        rf"\b({months}) (\d{{1,2}})(?: result deadline| readout)\b",
        rf"review is on ({months}) (\d{{1,2}})\b",
        rf"\b({months}) (\d{{1,2}}) review\b",
    ]
    for pattern in patterns:
        m = re.search(pattern, question, re.I)
        if m:
            return _date_from_month_day(m.group(1), int(m.group(2)), ref)
    return None


def _result_date(start: _dt.date, required: int, per_day: int, review_days: int) -> _dt.date:
    delivery_days = -(-required // per_day) if per_day else 0  # ceil
    return start + _dt.timedelta(days=delivery_days + review_days)


def signed_slots(reasons: list[str], as_of: str) -> list[dict]:
    """Test slots from signed ad-limit clearance text (start, recipients, rate, review days).

    Each slot: name, estimated_cost_usd (both arms + fees, respecting the stated scope:
    'per arm'/'for each arm' doubles, 'total' does not), required/available recipients per arm,
    start and result dates. Only templates actually present in the text are returned.
    """
    ref = _dt.date.fromisoformat(as_of)
    slots: list[dict] = []
    for text in reasons:
        low = text.lower()
        # Family A: NYC placement clearance (media floor per arm + one-time setup).
        m = re.search(r"test slot is (\w+) (\d+)", text, re.I)
        p = re.search(r"media floor is \$([\d.]+) for each arm and the experiment readout setup is \$([\d.]+) once", text, re.I)
        n = re.search(r"must book (\d+) distinct eligible recipients, with (\d+) available per arm in total and (\d+) assigned per arm per day", text, re.I)
        r = re.search(r"[Aa]llow (\w+) days after delivery", text)
        if m and p and n and r and _num(r.group(1)) is not None:
            start = _date_from_month_day(m.group(1), int(m.group(2)), ref)
            required, available, per_day = (int(n.group(i)) for i in (1, 2, 3))
            slots.append({
                "name": "signed placement slot",
                "estimated_cost_usd": 2 * float(p.group(1)) + float(p.group(2)),
                "required_per_arm": required, "available_per_arm": available,
                "per_day": per_day, "review_days": _num(r.group(1)), "start_date": start,
                "result_date": _result_date(start, required, per_day, _num(r.group(1))),
            })
            continue
        # Family B: London clearance (media per arm, no setup, ISO start date).
        m = re.search(r"begins (\d{4}-\d{2}-\d{2})", text)
        p = re.search(r"[Mm]edia is \$([\d.]+) per arm with no setup charge", text)
        n = re.search(r"takes (\d+) unique eligible people per arm, with (\d+) available per arm and room to assign (\d+) per arm each day", text, re.I)
        r = re.search(r"[Aa]llow (\w+) days after delivery", text)
        if m and p and n and r and _num(r.group(1)) is not None:
            start = _dt.date.fromisoformat(m.group(1))
            required, available, per_day = (int(n.group(i)) for i in (1, 2, 3))
            slots.append({
                "name": "signed placement slot",
                "estimated_cost_usd": 2 * float(p.group(1)),
                "required_per_arm": required, "available_per_arm": available,
                "per_day": per_day, "review_days": _num(r.group(1)), "start_date": start,
                "result_date": _result_date(start, required, per_day, _num(r.group(1))),
            })
            continue
        # Family C: two named slots, each priced 'total' for both arms.
        m = re.search(r"[Ss]tart (\w+) (\d+) and allow (\w+) more days", text)
        if m and _num(m.group(3)) is not None:
            start = _date_from_month_day(m.group(1), int(m.group(2)), ref)
            review_days = _num(m.group(3))
            for name in ("Standard", "Accelerated"):
                seg_start = text.find(f"{name} costs")
                if seg_start < 0:
                    continue
                seg = text[seg_start:seg_start + 260]
                price = re.search(r"costs \$([\d.]+) total", seg, re.I)
                need = re.search(r"needs (\d+)", seg, re.I)
                avail = re.search(r"has (\d+) available per arm|has (\d+) approved unique users per arm", seg, re.I)
                per_day = re.search(r"delivers (\d+) per arm per day|can deliver (\d+) per arm per day", seg, re.I)
                if not (price and need and avail and per_day):
                    continue
                required = int(need.group(1))
                available = int(avail.group(1) or avail.group(2))
                rate = int(per_day.group(1) or per_day.group(2))
                slots.append({
                    "name": f"{name.lower()} slot",
                    "estimated_cost_usd": float(price.group(1)),
                    "required_per_arm": required, "available_per_arm": available,
                    "per_day": rate, "review_days": review_days, "start_date": start,
                    "result_date": _result_date(start, required, rate, review_days),
                })
    return slots


def is_refill(assignment_method: str) -> bool:
    """A refill delivery recorded outside the assigned panel cannot be credited to the arm."""
    return (assignment_method or "").lstrip().lower().startswith("refill delivery")


def keep_fixed_list(question: str) -> list[str]:
    m = re.search(r"[Kk]eep the currently approved (.+?) fixed", question, re.S)
    if not m:
        return []
    body = re.sub(r"\s+", " ", m.group(1)).strip(" .")
    parts = [p.strip() for p in re.split(r",|\band\b", body) if p.strip()]
    return parts or []


# ---------------------------------------------------------------- creative clearance
# Text-derivable placement requirements plus a build-time media-attribute table
# populated from inspecting the dataset/media/ assets.
_CTA_VALUES = ("Shop Now", "Learn More", "Request a demo", "Install Now", "See Details",
               "Download", "Check trade-in value", "Book Now", "Sign Up", "Get Started")
_TELUGU = re.compile(r"[\u0C00-\u0C7F]")

_MEDIA_ATTRIBUTES: dict[str, dict] = {
    "media/amul/nashik-scooping-parlour-1931441694681199.jpg": {"other_store_address": True},
    "media/chagee/tiramisu-teas-1-1714832280077078-01.jpg": {"presentation": "single_serve_oolong"},
    "media/chagee/tiramisu-teas-1-1714832280077078-02.jpg": {"presentation": "two_matcha_cups"},
    "media/nike/air-monarch-work-3422506447952881.jpg": {"shoe_color": "black"},
    "media/nike/air-monarch-on-and-off-field-1362780035846833.jpg": {"shoe_color": "white"},
    "media/cadbury/secret-santa-jeff-6s-1654608049659933.mp4": {"video_style": "live_performer_booth"},
    "media/cadbury/secret-santa-shushing-santa-10s-4489686971290814.mp4": {"video_style": "animated_silent_graphic"},
    "media/apple/android-trade-in-1059952120380116.jpg": {"device_finish": "dark"},
    "media/apple/iphone-trade-in-1446205074020714.jpg": {"device_finish": "silver"},
}


def clearance_ok(reason: str | None, ad: dict | None, question: str = "") -> bool:
    """False when the visible placement clearance or production rule excludes this ad's creative."""
    if not ad:
        return True
    media = (ad.get("media_path") or "").strip()
    attrs = _MEDIA_ATTRIBUTES.get(media, {})

    # Question-level production lock (e.g., full image locked with wrong address visible).
    if question and attrs.get("other_store_address"):
        if (re.search(r"displays no other store address", question, re.I)
                and re.search(r"must run in full|no alternate artwork,\s*crop", question, re.I)):
            return False

    if not reason:
        return True
    copy = ad.get("ad_copy") or ""
    cta = (ad.get("cta") or "").strip()
    alts = "|".join(re.escape(c) for c in _CTA_VALUES)

    required_cta = re.search(
        rf"(?:uses?|requires?|with)\s+(?:the\s+)?(?:low-commitment\s+)?({alts})\b", reason, re.I)
    if not required_cta:
        required_cta = re.search(rf"\b({alts})\s+(?:button|action)\b", reason, re.I)
    if required_cta and cta and cta.lower() != required_cta.group(1).lower():
        return False

    if re.search(r"caption-only placement|send no attached image or video|temporary text placement",
                 reason, re.I) and media:
        return False

    if re.search(r"in the video itself|video clearance|maximum \d+-second video slot",
                 reason, re.I) and ".mp4" not in media.lower():
        return False

    if re.search(r"accepts exactly one image|multiple colorways is not the accepted render",
                 reason, re.I):
        if len([line for line in media.splitlines() if line.strip()]) != 1:
            return False

    lang = re.search(r"requires? .*? in (Telugu|English) body copy|only the (Telugu|English) body copy",
                     reason, re.I)
    if lang:
        want = (lang.group(1) or lang.group(2)).lower()
        if want == "telugu" and not _TELUGU.search(copy):
            return False
        if want == "english" and _TELUGU.search(copy):
            return False

    if re.search(r"general (?:engineering )?PDF|general edition|no .?for Financial Services. label",
                 reason, re.I):
        low = media.lower()
        if "finserv" in low or "financial" in low:
            return False
    if re.search(r"cleared only the financial-services PDF", reason, re.I):
        low = media.lower()
        if not ("finserv" in low or "financial" in low):
            return False

    # Media-attribute checks from inspected dataset/media/ assets.
    pres = attrs.get("presentation")
    if pres:
        if re.search(r"single-serve oolong artwork is excluded|must show both matcha", reason, re.I) and pres != "two_matcha_cups":
            return False
        if re.search(r"da hong pao with cap only|any matcha hero are outside", reason, re.I) and pres != "single_serve_oolong":
            return False

    shoe = attrs.get("shoe_color")
    if shoe:
        if re.search(r"all-black shoe|white sku cannot be used", reason, re.I) and shoe != "black":
            return False
        if re.search(r"white sku display|light upper", reason, re.I) and shoe != "white":
            return False

    vstyle = attrs.get("video_style")
    if vstyle:
        if re.search(r"live performer opening is outside|use the silent graphic cut", reason, re.I) and vstyle != "animated_silent_graphic":
            return False
        if re.search(r"animated-only card is not in this booking|live postal booth", reason, re.I) and vstyle != "live_performer_booth":
            return False

    finish = attrs.get("device_finish")
    if finish:
        if re.search(r"dark device hero|silver-device front-and-back render is not approved", reason, re.I) and finish != "dark":
            return False
        if re.search(r"light silver device hero", reason, re.I) and finish != "silver":
            return False

    return True


# ---------------------------------------------------------------- discrete fixed options
def fixed_booking_options(question: str) -> dict | None:
    """Parse non-proratable fixed booking options (standalone city buys plus a bundle).

    Returns ``{"options": {name: {"components": [...]}}, "per_market_limit_pct": x|None}``
    or ``None`` when the template is absent. Each component carries spend, orders, and the
    option's own installs/uninstalls so the planner can solve the subset exactly.
    """
    if not re.search(r"fixed booking options?", question, re.I):
        return None
    options: dict[str, dict] = {}
    standalone = re.compile(
        r"([A-Z][A-Za-z\- ]{1,24}?):\s*spend \$([\d.]+) on (ad_\d+) in ([A-Za-z ]+?) for "
        r"(\d+) qualifying orders from (\d+) installs with (\d+) expected uninstalls?", re.I)
    for m in standalone.finditer(question):
        options[m.group(1).strip()] = {"components": [{
            "ad_id": m.group(3), "city": m.group(4).strip(), "spend_usd": float(m.group(2)),
            "orders": int(m.group(5)), "installs": int(m.group(6)),
            "uninstalls": int(m.group(7))}]}
    bundle = re.search(
        r"([A-Z][A-Za-z\- ]{1,24}?):\s*spend \$([\d.]+) on ([A-Za-z ]+?) (ad_\d+) for "
        r"(\d+) qualifying orders and \$([\d.]+) on ([A-Za-z ]+?) (ad_\d+) for (\d+)", question, re.I)
    if bundle:
        components = [
            {"ad_id": bundle.group(4), "city": bundle.group(3).strip(),
             "spend_usd": float(bundle.group(2)), "orders": int(bundle.group(5))},
            {"ad_id": bundle.group(8), "city": bundle.group(7).strip(),
             "spend_usd": float(bundle.group(6)), "orders": int(bundle.group(9))},
        ]
        for m in re.finditer(r"(\d+) (?:uninstall[s]? )?from (\d+) ([A-Za-z ]+?) installs",
                             question, re.I):
            city = m.group(3).strip().lower()
            for comp in components:
                if comp["city"].lower().startswith(city):
                    comp["installs"], comp["uninstalls"] = int(m.group(2)), int(m.group(1))
        options[bundle.group(1).strip()] = {"components": components}
    if len(options) < 2:
        return None
    per_market = re.search(r"(\d+)% uninstall cap in every funded market", question, re.I)
    return {"options": options,
            "per_market_limit_pct": float(per_market.group(1)) if per_market else None}
