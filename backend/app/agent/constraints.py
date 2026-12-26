"""Deterministic constraint extraction, strict affirmative gate, and context trimming."""

import json
import re
from typing import Any, Literal

from app.agent.options_gate import normalize_dish_name
from app.agent.spice import (
    SPICE_MAX_BOUND,
    SPICE_MAX_MILD,
    SPICE_MEDIUM_RANGE,
    SPICE_MIN_BOUND,
    SPICE_MIN_SPICY,
    SPICE_MIN_VERY_SPICY,
    clamp_spice,
    extract_relative_spice,
    extract_spice_constraints,
    format_spice_label,
    is_spiciest_request,
    is_sweet_request,
)

__all__ = [
    "SPICE_MAX_BOUND",
    "SPICE_MAX_MILD",
    "SPICE_MEDIUM_RANGE",
    "SPICE_MIN_BOUND",
    "SPICE_MIN_SPICY",
    "SPICE_MIN_VERY_SPICY",
    "clamp_spice",
    "extract_included_allergens",
    "extract_relative_spice",
    "extract_spice_constraints",
    "format_spice_label",
    "is_spiciest_request",
    "is_sweet_request",
    "normalize_dish_name",
]

# Strict bare affirmatives allowed to trigger place_order when a preview is pending.
# Anything extra (e.g. "yes but make it two") MUST return False and void the preview.
_STRICT_AFFIRMATIVES: frozenset[str] = frozenset(
    {
        "yes",
        "y",
        "yep",
        "yup",
        "yeah",
        "confirm",
        "confirmed",
        "confirm it",
        "confirm order",
        "place it",
        "place order",
        "place the order",
        "haan",
        "han",
        "haa",
        "ha",
        "haanji",
        "hanji",
        "ji",
        "ok",
        "okay",
        "sure",
        "go ahead",
        "proceed",
        "done",
        "do it",
        "haan place it",
        "yes please",
    }
)

_ALLERGEN_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b(?:no|without|avoid|free of|allergic to)\s+peanuts?\b|\bpeanut[- ]free\b", "peanut"),
    (
        r"\b(?:no|without|avoid|free of|allergic to)\s+tree\s*nuts?\b"
        r"|\btree[- ]nut[- ]free\b|\bno\s+nuts?\b",
        "tree_nut",
    ),
    (
        r"\b(?:no|without|avoid|free of|allergic to)\s+dairy\b"
        r"|\bdairy[- ]free\b|\bno\s+milk\b",
        "dairy",
    ),
    (
        r"\b(?:no|without|avoid|free of|allergic to)\s+gluten\b|\bgluten[- ]free\b",
        "gluten",
    ),
    (r"\b(?:no|without|avoid|free of|allergic to)\s+soy(?:a)?\b|\bsoy[- ]free\b", "soy"),
    (r"\b(?:no|without|avoid|free of|allergic to)\s+eggs?\b|\begg[- ]free\b", "egg"),
    (
        r"\b(?:no|without|avoid|free of|allergic to)\s+shellfish\b|\bshellfish[- ]free\b",
        "shellfish",
    ),
)

_BUDGET_PATTERNS: tuple[str, ...] = (
    r"(?:under|below|within|max|maximum|upto|up to|budget|at most|less than)"
    r"\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})(?!\s*(?:min|mins|minute|minutes|hr|hour|hours)\b)",
    r"(?:₹|rs\.?|inr)\s*(\d{2,5})\s*(?:or less|max|budget|limit)",
    r"<=\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})(?!\s*(?:min|mins|minute|minutes)\b)",
)

_ETA_HALF_HOUR_RE = re.compile(
    r"\b(?:half\s+an\s+hour|half\s+hour|aadhe\s+ghante|adhe\s+ghante)\b",
    re.IGNORECASE,
)
_ETA_PATTERNS: tuple[str, ...] = (
    r"\b(?:in|within|under|below|max|maximum|at most|less than|arriving in|arrive in|deliver in)"
    r"\s+(\d{1,3})\s*(?:min|mins|minute|minutes)\b",
    r"\b(\d{1,3})\s*(?:min|mins|minute|minutes)\s*(?:delivery|mein|me|ke andar|max|or less)\b",
    r"\b(\d{1,3})\s*-\s*(?:min|minute)\s+delivery\b",
)

_REFERENT_EDIT_RE = re.compile(
    r"\b(?:make it (?:two|three|four|five|\d+)|add (?:one|1|another) more|double it|remove it|"
    r"cancel it|change it|increase it|decrease it)\b",
    re.IGNORECASE,
)

_NON_FOOD_ONLY_RE = re.compile(
    r"^\s*(?:hi|hello|hey|namaste|good (?:morning|afternoon|evening)|"
    r"something (?:nice|good|tasty|yummy)|anything|surprise me|"
    r"what do you recommend|help|i'?m hungry|hungry|suggest something)[!.?\s]*$",
    re.IGNORECASE,
)


def is_strict_affirmative(text: str) -> bool:
    """Return True ONLY for a bare affirmative reply with no extra edit instructions."""
    cleaned = re.sub(r"[.!?,]+$", "", text.strip().lower())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned in _STRICT_AFFIRMATIVES


_ALLERGEN_CANON: tuple[tuple[str, str], ...] = (
    (r"\btree\s*nuts?\b|\bnuts?\b", "tree_nut"),
    (r"\bpeanuts?\b", "peanut"),
    (r"\bdairy\b|\bmilk\b", "dairy"),
    (r"\bgluten\b", "gluten"),
    (r"\bsoy(?:a)?\b", "soy"),
    (r"\beggs?\b", "egg"),
    (r"\bshellfish\b", "shellfish"),
)
_ALLERGEN_TOKEN_GROUP = r"(?:tree\s*nuts?|peanuts?|dairy|milk|gluten|soy(?:a)?|eggs?|shellfish)"
_NEG_LIST_GROUP = rf"{_ALLERGEN_TOKEN_GROUP}(?:\s*(?:,|and|or)\s*{_ALLERGEN_TOKEN_GROUP})*"
# Coordinated English & Hinglish negation clauses (ALWAYS exclusions, NEVER inclusions).
_NEGATED_ALLERGEN_CLAUSE_RE = re.compile(
    rf"\b(?:"
    rf"(?:don'?t|do\s+not|doesn'?t|does\s+not|won'?t|shouldn'?t|must\s+not|can'?t)\s+"
    rf"(?:contain|contains|have|has|include|includes)\s+"
    rf"|not\s+(?:containing|contain|with|having|including)\s+"
    rf"|contains?\s+no\s+"
    rf"|with\s+no\s+"
    rf"|without\s+"
    rf"|no\s+"
    rf"|avoid\s+"
    rf"|free\s+of\s+"
    rf"|allergic\s+to\s+"
    rf"|bina\s+"
    rf")({_NEG_LIST_GROUP})\b"
    rf"|\b({_ALLERGEN_TOKEN_GROUP})\s+(?:nahi|nhi|mat|free|ke\s+bina)\b"
    rf"|\b({_ALLERGEN_TOKEN_GROUP})[- ]free\b",
    re.IGNORECASE,
)


def _canon_allergens_in_span(span: str) -> list[str]:
    found: list[str] = []
    for pat, canon in _ALLERGEN_CANON:
        if re.search(pat, span, re.IGNORECASE) and canon not in found:
            found.append(canon)
    return found


_LOCKED_ALLERGEN_CLAUSE_RE = re.compile(
    rf"\b(?:allergic\s+to|can'?t\s+eat|cannot\s+eat|intolerant\s+to|severe\s+allergy\s+to)\s+"
    rf"({_NEG_LIST_GROUP})\b"
    rf"|\b({_ALLERGEN_TOKEN_GROUP})\s+(?:allergy|intolerance)\b",
    re.IGNORECASE,
)
_RELAX_ALLERGEN_RE = re.compile(
    rf"\b(?:allow|include|enable|unblock)\s+({_NEG_LIST_GROUP})\b"
    rf"|\b(?:remove|clear|drop|ignore)\s+(?:the\s+)?({_ALLERGEN_TOKEN_GROUP})\s+filter\b"
    rf"|\b({_ALLERGEN_TOKEN_GROUP})\s+is\s+(?:fine|ok|okay|allowed)\b",
    re.IGNORECASE,
)


def extract_allergen_exclusions_classified(text: str) -> tuple[list[str], list[str]]:
    """Classify chat-stated allergen exclusions into (locked_allergies, soft_preferences).

    - LOCKED (allergy): 'allergic to X', 'X allergy', 'can't eat X', 'cannot eat X'.
      Tighten-only for the entire chat; only profile changes it.
    - SOFT (preference): 'gluten free', 'X-free', 'no X', 'without X', 'don't contain X',
      'avoid X', 'bina X', 'X nahi'. Relaxable by 'allow X' / 'X is fine' / New order,
      and overridden for one turn if the user directly names a dish containing it.
    """
    lower = (text or "").lower()
    if not lower:
        return [], []
    locked: list[str] = []
    for m in _LOCKED_ALLERGEN_CLAUSE_RE.finditer(lower):
        span = next((g for g in m.groups() if g), "")
        for alg in _canon_allergens_in_span(span):
            if alg not in locked:
                locked.append(alg)

    scrubbed = _LOCKED_ALLERGEN_CLAUSE_RE.sub(" ", lower)
    soft: list[str] = []
    for pattern, allergen in _ALLERGEN_PATTERNS:
        if re.search(pattern, scrubbed) and allergen not in locked and allergen not in soft:
            soft.append(allergen)
    for m in _NEGATED_ALLERGEN_CLAUSE_RE.finditer(scrubbed):
        span = next((g for g in m.groups() if g), "")
        for alg in _canon_allergens_in_span(span):
            if alg not in locked and alg not in soft:
                soft.append(alg)
    return sorted(locked), sorted(soft)


def extract_allergen_relaxations(text: str) -> list[str]:
    """Parse explicit soft-allergen relaxation phrases ('allow X', 'X is fine', etc.)."""
    lower = (text or "").lower()
    if not lower:
        return []
    found: list[str] = []
    for m in _RELAX_ALLERGEN_RE.finditer(lower):
        span = next((g for g in m.groups() if g), "")
        for alg in _canon_allergens_in_span(span):
            if alg not in found:
                found.append(alg)
    return sorted(found)


def extract_session_constraints(text: str) -> tuple[list[str], int | None]:
    """Extract allergen exclusions (union of locked & soft) and hard budget cap."""
    locked, soft = extract_allergen_exclusions_classified(text)
    allergens = sorted(set(locked) | set(soft))

    lower = text.lower()
    budget_cap: int | None = None
    for pattern in _BUDGET_PATTERNS:
        m = re.search(pattern, lower)
        if m:
            val = int(m.group(1))
            if val > 0:
                budget_cap = min(budget_cap, val) if budget_cap is not None else val

    return allergens, budget_cap


_DISH_FILLER_RE = re.compile(
    r"\b(?:a|an|the|some|any|option|options|dish|dishes|item|items|something|one|please|pls)\b",
    re.IGNORECASE,
)


def strip_dish_filler(text: str) -> str:
    """Strip conversational filler words ('a dosa option' -> 'dosa')."""
    cleaned = _DISH_FILLER_RE.sub(" ", (text or "").strip())
    return re.sub(r"\s+", " ", cleaned).strip(" .,!?")


_ORDINAL_OR_PICK_RE = re.compile(
    r"^\s*(?:the\s+|option\s+|number\s+|#\s*)?"
    r"(?:1st|2nd|3rd|4th|5th|first|second|third|fourth|fifth|\d+)(?:\s+one)?\s*[.!?]*$"
    r"|\badd\s+D\d{3,5}\b",
    re.IGNORECASE,
)
_REF_EDIT_ORDER_RE = re.compile(
    r"\b(?:make\s+it\s+(?:two|three|four|five|\d+)|double\s+it|one\s+more|another\s+one|"
    r"remove\s+it|increase\s+it|decrease\s+it)\b",
    re.IGNORECASE,
)
_HINGLISH_ORDER_RE = re.compile(
    r"\b(?:chahiye|de\s*do|dedo|dena|la\s*do|lado|bhej\s*do|bhejdo|manga\s*do|mangado|"
    r"mangao|daal\s*do|daalo|dalo|lagao|laga\s*do)\b",
    re.IGNORECASE,
)
_ORDER_INTENT_RE = re.compile(
    r"\b(?:order|get\s+me|i\s+want|i'?d\s+like|i\s+would\s+like|add|buy|book|give\s+me|"
    r"pack|send|pick|choose|select|replace|swap|change|switch|cancel|clear|empty|confirm|"
    r"yes|haan|han|place\s+it|for\s+(?:two|three|four|five|\d+)|"
    r"\d+\s*(?:plates?|orders?|pcs|pieces|bowls?|x)|please)\b"
    r"|\b\S+\s+from\s+\S+\b",
    re.IGNORECASE,
)
_STRONG_BROWSE_RE = re.compile(
    r"\b(?:options?|show|suggest|what'?s\s+available|whats\s+available|"
    r"what\s+[^.?!]{0,30}\bdo\s+you\s+have|"
    r"kya\s+hai|dikhao|dikhado|batao|bataao)\b",
    re.IGNORECASE,
)
_WEAK_BROWSE_RE = re.compile(
    r"\b(?:any|recommend|ideas?|whatever|available|browse|list|menu)\b",
    re.IGNORECASE,
)


def is_browse_only_intent(text: str) -> bool:
    """Classify BROWSE vs ORDER using explicit two-tier rules (no word-count heuristic).

    1. Deterministic picks (card clicks `add D...`, ordinals, bare numbers), referent edits,
       and Hinglish order verbs -> False (ORDER).
    2. STRONG browse (`options`, `show`, `suggest`, `what ... do you have`, `dikhao`,
       `kya hai`, `batao`) wins over order wording -> True (BROWSE).
    3. Strong ORDER wording (`order`, `get me`, `I want`, `add`, `buy`, `book`, `X please`,
       quantities, `for two/three/N`, `X from Y`, swap/replace/clear) beats weak browse
       -> False (ORDER).
    4. WEAK browse (`any`, `recommend`, `ideas`, `whatever`) or no order wording
       -> True (BROWSE / cards-first).
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    if _ORDINAL_OR_PICK_RE.search(cleaned):
        return False
    if _REF_EDIT_ORDER_RE.search(cleaned):
        return False
    if _HINGLISH_ORDER_RE.search(cleaned):
        return False
    if _STRONG_BROWSE_RE.search(cleaned):
        return True
    if _ORDER_INTENT_RE.search(cleaned):
        return False
    if _WEAK_BROWSE_RE.search(cleaned):
        return True
    return True


_INCLUDE_CLAUSE_RE = re.compile(
    rf"\b(?:with|containing|contains|that\s+contain(?:s)?|contain|has|have|jisme|isme|"
    rf"include(?:s|d)?)\s+({_ALLERGEN_TOKEN_GROUP}(?:\s*(?:,|and|or)\s*{_ALLERGEN_TOKEN_GROUP})*)",
    re.IGNORECASE,
)
_REMAINS_CLAUSE_RE = re.compile(
    rf"\b(?:keep\s+)?({_ALLERGEN_TOKEN_GROUP})\s+(?:remains?|stays?|rahe|chahiye)\b",
    re.IGNORECASE,
)


def extract_included_allergens(text: str) -> tuple[list[str], Literal["all", "any"]]:
    """Parse 'must contain' allergens ('with / containing / that contain / has / jisme').

    Returns (sorted_allergens, mode) where mode is 'any' if joined by 'or', else 'all'.
    Never treats negated clauses ('no soy', 'don't contain peanuts', 'doesn't have dairy',
    'not containing gluten', 'bina dairy', 'gluten nahi') as inclusion.
    """
    lower = (text or "").lower()
    if not lower:
        return [], "all"

    # Strip ALL explicit negation clauses first (including coordinated lists & Hinglish).
    scrubbed = _NEGATED_ALLERGEN_CLAUSE_RE.sub(" ", lower)
    for pat, _ in _ALLERGEN_PATTERNS:
        scrubbed = re.sub(pat, " ", scrubbed)

    found: list[str] = []
    mode: Literal["all", "any"] = "all"
    for m in _INCLUDE_CLAUSE_RE.finditer(scrubbed):
        span = m.group(1)
        if re.search(r"\bor\b", span, re.IGNORECASE) and not re.search(
            r"\band\b", span, re.IGNORECASE
        ):
            mode = "any"
        for alg in _canon_allergens_in_span(span):
            if alg not in found:
                found.append(alg)

    for m in _REMAINS_CLAUSE_RE.finditer(scrubbed):
        for alg in _canon_allergens_in_span(m.group(1)):
            if alg not in found:
                found.append(alg)

    return sorted(found), mode


_BUDGET_CLEAR_RE = re.compile(
    r"\b(?:no\s+budget(?:\s+limit)?|remove\s+(?:the\s+)?budget|clear\s+(?:the\s+)?budget|"
    r"ignore\s+(?:the\s+)?budget|any\s+budget|budget\s+hatao|no\s+price\s+limit)\b",
    re.IGNORECASE,
)
_BUDGET_UPDATE_PATTERNS: tuple[str, ...] = (
    r"\b(?:raise|increase|bump|change|set|make|update)\s+(?:it|the\s+budget|my\s+budget|budget)"
    r"\s+(?:to|at)\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\b(?!\s*(?:min|mins|minute|minutes)\b)",
    r"\b(?:budget|limit)\s*(?:of|is|to)?\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\s*(?:tak|max|limit)?\b"
    r"(?!\s*(?:min|mins|minute|minutes)\b)",
    r"(?:under|below|within|max|maximum|upto|up to|at most|less than)"
    r"\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})(?!\s*(?:min|mins|minute|minutes|hr|hour|hours)\b)",
    r"(?:₹|rs\.?|inr)\s*(\d{2,5})\s*(?:or less|max|budget|limit|tak)",
    r"<=\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})(?!\s*(?:min|mins|minute|minutes)\b)",
)
_ETA_CLEAR_RE = re.compile(
    r"\b(?:no\s+(?:time|eta|delivery\s+time)\s+limit|ignore\s+(?:the\s+)?(?:time|eta)|"
    r"remove\s+(?:the\s+)?(?:time|eta)\s+limit|any\s+time)\b",
    re.IGNORECASE,
)


def extract_budget_update(text: str) -> tuple[bool, int | None]:
    """Return (has_update, new_cap) for an explicit user budget statement.

    Unlike allergens/diet (always tighten-only), the user may explicitly raise or
    clear their own session budget cap ('raise it to 600', 'no budget limit',
    'budget 500 tak').
    """
    lower = (text or "").lower()
    if _BUDGET_CLEAR_RE.search(lower):
        return True, None
    for pattern in _BUDGET_UPDATE_PATTERNS:
        m = re.search(pattern, lower)
        if m:
            val = int(m.group(1))
            if val > 0:
                return True, val
    return False, None


def extract_eta_update(text: str) -> tuple[bool, int | None]:
    """Return (has_update, new_eta_cap) for an explicit user ETA statement."""
    if _ETA_CLEAR_RE.search(text or ""):
        return True, None
    val = extract_eta_cap(text)
    if val is not None:
        return True, val
    return False, None


_MIN_PRICE_CLEAR_RE = re.compile(
    r"\b(?:no\s+min(?:imum)?(?:\s+price)?|remove\s+(?:the\s+)?min(?:imum)?|"
    r"clear\s+(?:the\s+)?min(?:imum)?|ignore\s+(?:the\s+)?min(?:imum)?|any\s+min(?:imum)?)\b",
    re.IGNORECASE,
)
_RANGE_PATTERNS: tuple[str, ...] = (
    r"\bbetween\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\s*(?:and|to|[-–])\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\b",
    r"(?:₹|rs\.?|inr)?\s*(\d{2,5})\s+(?:to)\s+(?:₹|rs\.?|inr)?\s*(\d{2,5})\b"
    r"(?!\s*(?:min|mins|minute|minutes|hr|hour|hours)\b)",
    r"(?:₹|rs\.?|inr)?\s*(\d{2,5})\s*[-–]\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\b"
    r"(?!\s*(?:min|mins|minute|minutes|hr|hour|hours)\b)",
)
_MIN_PRICE_PATTERNS: tuple[str, ...] = (
    r"\b(?:above|over|more\s+than|greater\s+than|at\s+least|min|minimum|starting(?:\s+from|\s+at)?)"
    r"\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})\b(?!\s*(?:min|mins|minute|minutes|hr|hour|hours)\b)",
    r"(?:₹|rs\.?|inr)?\s*(\d{2,5})\s*(?:se\s+upar|se\s+zyada|se\s+jyada|or\s+more|and\s+above)\b",
)
_MAX_PRICE_HINGLISH_RE = re.compile(
    r"(?:₹|rs\.?|inr)?\s*(\d{2,5})\s*(?:se\s+neeche|se\s+niche|se\s+kam|tak)\b"
    r"(?!\s*(?:min|mins|minute|minutes|hr|hour|hours)\b)",
    re.IGNORECASE,
)


def extract_price_range_update(
    text: str,
) -> tuple[bool, int | None, bool, int | None]:
    """Extract (min_updated, new_min, max_updated, new_max) deterministically.

    Supports:
    - 'between X and Y', 'X to Y', 'X-Y'
    - 'above/over/more than/at least X' and Hinglish 'X se upar'
    - 'below/under/upto/budget Y' and Hinglish 'Y se neeche', 'Y se kam', 'Y tak'
    - 'no minimum' (clears min_price) and 'no budget limit' (clears max_price)
    """
    lower = (text or "").lower()
    min_updated = False
    new_min: int | None = None
    max_updated = False
    new_max: int | None = None

    if _MIN_PRICE_CLEAR_RE.search(lower):
        min_updated, new_min = True, None
    if _BUDGET_CLEAR_RE.search(lower):
        max_updated, new_max = True, None

    for pat in _RANGE_PATTERNS:
        m = re.search(pat, lower)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            if lo > hi:
                lo, hi = hi, lo
            if lo >= 0:
                min_updated, new_min = True, lo
            if hi > 0:
                max_updated, new_max = True, hi
            return min_updated, new_min, max_updated, new_max

    if not min_updated:
        for pat in _MIN_PRICE_PATTERNS:
            m = re.search(pat, lower)
            if m:
                val = int(m.group(1))
                if val >= 0:
                    min_updated, new_min = True, val
                    break

    if not max_updated:
        b_upd, b_val = extract_budget_update(lower)
        if b_upd and b_val is not None:
            max_updated, new_max = True, b_val
        else:
            mh = _MAX_PRICE_HINGLISH_RE.search(lower)
            if mh:
                val = int(mh.group(1))
                if val > 0:
                    max_updated, new_max = True, val

    return min_updated, new_min, max_updated, new_max


_CAP_ONLY_FILLER_RE = re.compile(
    r"\b(?:raise|increase|bump|change|set|make|update|keep|put|it|to|at|the|my|a|an|for|is|now|"
    r"budget|limit|price|cap|time|eta|delivery|min|mins|minute|minutes|half|hour|aadhe|adhe|ghante|"
    r"tak|max|maximum|minimum|under|below|within|upto|up|at most|at least|less|more|greater|than|"
    r"above|over|between|and|or|no|remove|clear|ignore|any|hatao|please|pls|ok|okay|actually|"
    r"instead|arriving|arrive|deliver|in|mein|me|ke|andar|se|upar|neeche|niche|kam|zyada|jyada|"
    r"rs|inr|rupees|spicy|hot|mild|not|extra|very|tikha|teekha|spice|level|but|starting|from)\b"
    r"|₹|\d+|[.,!?:\-–]",
    re.IGNORECASE,
)


def is_cap_only_update(text: str) -> bool:
    """Return True when a message only updates/clears a session cap (price, ETA, or spice)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    min_u, _, max_u, _ = extract_price_range_update(cleaned)
    e_upd, _ = extract_eta_update(cleaned)
    min_s, max_s = extract_spice_constraints(cleaned)
    if not (min_u or max_u or e_upd or min_s is not None or max_s is not None):
        return False
    # After stripping cap/filler words, punctuation, and numbers, nothing substantive may remain.
    leftover = _CAP_ONLY_FILLER_RE.sub("", cleaned)
    leftover = re.sub(r"\s+", "", leftover)
    return len(leftover) == 0


def merge_budget_caps(existing: int | None, new_cap: int | None) -> int | None:
    """Session budget caps only tighten (take the smaller cap)."""
    if existing is None:
        return new_cap
    if new_cap is None:
        return existing
    return min(existing, new_cap)


def extract_eta_cap(text: str) -> int | None:
    """Extract a delivery-time cap (minutes) deterministically from English/Hinglish text.

    Returns None for phrases without a numeric time (e.g. 'fast delivery', 'asap').
    """
    lower = (text or "").lower()
    cap: int | None = None
    if _ETA_HALF_HOUR_RE.search(lower):
        cap = 30
    for pattern in _ETA_PATTERNS:
        m = re.search(pattern, lower)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 180:
                cap = min(cap, val) if cap is not None else val
    return cap


def merge_eta_caps(existing: int | None, new_cap: int | None) -> int | None:
    """Session ETA caps only tighten (take the smaller cap)."""
    return merge_budget_caps(existing, new_cap)


# Spice vocabulary and parsing live in app.agent.spice (single source of truth).



def needs_clarification(text: str, *, cart_is_empty: bool) -> str | None:
    """Return a single clarifying question if there is no food signal or no referent."""
    if _NON_FOOD_ONLY_RE.match(text):
        return (
            "What kind of food are you in the mood for — a dish, cuisine, spice level, "
            "or budget?"
        )
    if cart_is_empty and _REFERENT_EDIT_RE.search(text):
        return "Your cart is empty — which dish would you like me to add?"
    return None


def trim_tool_result(payload: Any, max_chars: int = 900) -> str:
    """Serialize tool results as compact, ALWAYS-VALID JSON (never slice mid-structure).

    For `search_restaurants` and `get_menu`, emits a compact structured summary of the
    top dishes (id, name, restaurant, price, spice, eta, allergens) so the model never
    sees truncated JSON (which caused stray `"]}"` replies).
    """
    if isinstance(payload, dict):
        if "restaurants" in payload and isinstance(payload["restaurants"], list):
            compact_opts: list[dict[str, Any]] = []
            for r in payload["restaurants"]:
                r_name = r.get("name", "")
                r_eta = r.get("eta_minutes")
                for d in r.get("matching_dishes") or []:
                    compact_opts.append(
                        {
                            "id": d.get("id"),
                            "name": d.get("name"),
                            "restaurant": r_name,
                            "price": d.get("price"),
                            "spice": d.get("spice_level"),
                            "eta": (
                                d.get("eta_minutes")
                                if d.get("eta_minutes") is not None
                                else r_eta
                            ),
                            "allergens": d.get("allergens") or [],
                        }
                    )
                    if len(compact_opts) >= 5:
                        break
                if len(compact_opts) >= 5:
                    break
            summary: dict[str, Any] = {"options": compact_opts}
            if payload.get("notes"):
                summary["notes"] = payload["notes"]
            return json.dumps(summary, ensure_ascii=False, separators=(",", ":"))

        if "restaurant" in payload and "dishes" in payload and isinstance(payload["dishes"], list):
            rest = payload.get("restaurant") or {}
            compact_dishes = [
                {
                    "id": d.get("id"),
                    "name": d.get("name"),
                    "price": d.get("price"),
                    "spice": d.get("spice_level"),
                    "eta": d.get("eta_minutes"),
                    "allergens": d.get("allergens") or [],
                }
                for d in payload["dishes"][:8]
            ]
            return json.dumps(
                {
                    "restaurant": {
                        "id": rest.get("id"),
                        "name": rest.get("name"),
                        "is_open": rest.get("is_open", True),
                        "eta": rest.get("eta_minutes"),
                    },
                    "dishes": compact_dishes,
                    "hidden_count": payload.get("hidden_count", 0),
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )

    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def format_history_plain_text(
    messages: list[dict[str, str]],
    max_messages: int = 4,
) -> list[dict[str, str]]:
    """Keep the last N messages compacted as plain text (portable across providers)."""
    recent = messages[-max_messages:]
    out: list[dict[str, str]] = []
    for m in recent:
        role = m.get("role", "user")
        if role not in {"user", "assistant"}:
            role = "user"
        content = str(m.get("content", ""))[:300]
        if content:
            out.append({"role": role, "content": content})
    return out
