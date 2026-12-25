"""Deterministic constraint extraction, strict affirmative gate, and context trimming."""

import json
import re
from typing import Any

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


def extract_session_constraints(text: str) -> tuple[list[str], int | None]:
    """Extract tighten-only allergen exclusions and hard budget cap from user text."""
    lower = text.lower()
    allergens: list[str] = []
    for pattern, allergen in _ALLERGEN_PATTERNS:
        if re.search(pattern, lower):
            if allergen not in allergens:
                allergens.append(allergen)

    budget_cap: int | None = None
    for pattern in _BUDGET_PATTERNS:
        m = re.search(pattern, lower)
        if m:
            val = int(m.group(1))
            if val > 0:
                budget_cap = min(budget_cap, val) if budget_cap is not None else val

    return sorted(allergens), budget_cap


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


_MILD_RE = re.compile(
    r"\b(?:mild|not\s+spicy|less\s+spicy|no\s+spice|low\s+spice|kam\s+tikha|kam\s+teekha)\b",
    re.IGNORECASE,
)
_SPICIEST_RE = re.compile(
    r"\b(?:spiciest|hottest|most\s+spicy|sabse\s+teekha|sabse\s+tikha|max(?:imum)?\s+spice)\b",
    re.IGNORECASE,
)
_VERY_SPICY_RE = re.compile(
    r"\b(?:very\s+spicy|extra\s+spicy|bahut\s+teekha|bahut\s+tikha|super\s+spicy)\b",
    re.IGNORECASE,
)
_SPICY_RE = re.compile(
    r"\b(?:spicy|hot|fiery|tikha|teekha|mirchi|chatpata)\b",
    re.IGNORECASE,
)
_SWEET_REQ_RE = re.compile(
    r"\b(?:something\s+sweet|sweets?|desserts?|mithai|meetha|metha)\b",
    re.IGNORECASE,
)


def is_spiciest_request(text: str) -> bool:
    """Return True for superlative spice requests ('spiciest', 'hottest', 'sabse teekha')."""
    return bool(_SPICIEST_RE.search(text or ""))


def is_sweet_request(text: str) -> bool:
    """Return True when the user explicitly asks for sweets/desserts."""
    return bool(_SWEET_REQ_RE.search(text or ""))


_MILDLY_SPICY_RE = re.compile(
    r"\b(?:mildly\s+spicy|slightly\s+spicy|medium\s+spicy|moderately\s+spicy|"
    r"medium\s+spice|thoda\s+teekha|thoda\s+tikha)\b",
    re.IGNORECASE,
)
_REL_SAME_SPICE_RE = re.compile(
    r"\b(?:same\s+spice(?:\s+level)?|same\s+level(?:\s+(?:pe|pay))?|isi\s+level(?:\s+(?:pe|pay))?|"
    r"as\s+spicy|utna\s+hi\s+teekha|utna\s+hi\s+tikha)\b",
    re.IGNORECASE,
)


def clamp_spice(val: int) -> int:
    """Clamp spice level strictly to the catalog range 0..5."""
    return max(0, min(5, int(val)))
_REL_MORE_SPICE_RE = re.compile(
    r"\b(?:more\s+spicy|spicier|hotter|thoda\s+aur\s+teekha|aur\s+teekha|aur\s+tikha|"
    r"thoda\s+aur\s+tikha)\b",
    re.IGNORECASE,
)
_REL_LESS_SPICE_RE = re.compile(
    r"\b(?:less\s+spicy|milder|kam\s+teekha|kam\s+tikha)\b",
    re.IGNORECASE,
)


def extract_relative_spice(text: str) -> str | None:
    """Return 'same', 'more', 'less', or None for relative spice phrases."""
    s = (text or "").strip()
    if not s or is_sweet_request(s):
        return None
    if _REL_SAME_SPICE_RE.search(s):
        return "same"
    if _REL_MORE_SPICE_RE.search(s):
        return "more"
    if _REL_LESS_SPICE_RE.search(s):
        return "less"
    return None


def extract_spice_constraints(text: str) -> tuple[int | None, int | None]:
    """Map spice words deterministically (ignoring spice filters on sweet requests)."""
    if is_sweet_request(text):
        return None, None
    if _MILDLY_SPICY_RE.search(text):
        return 2, 3
    if _MILD_RE.search(text):
        return None, 1
    if _VERY_SPICY_RE.search(text):
        return 4, None
    if _SPICY_RE.search(text):
        return 3, None
    return None, None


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
