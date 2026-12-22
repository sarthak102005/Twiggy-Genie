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
    r"\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})",
    r"(?:₹|rs\.?|inr)\s*(\d{2,5})\s*(?:or less|max|budget|limit)",
    r"<=\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})",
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


def merge_budget_caps(existing: int | None, new_cap: int | None) -> int | None:
    """Session budget caps only tighten (take the smaller cap)."""
    if existing is None:
        return new_cap
    if new_cap is None:
        return existing
    return min(existing, new_cap)


_MILD_RE = re.compile(
    r"\b(?:mild|not\s+spicy|less\s+spicy|no\s+spice|low\s+spice|kam\s+tikha|kam\s+teekha)\b",
    re.IGNORECASE,
)
_SPICY_RE = re.compile(
    r"\b(?:spicy|hot|fiery|tikha|teekha|mirchi|extra\s+spicy|very\s+spicy|chatpata)\b",
    re.IGNORECASE,
)


def extract_spice_constraints(text: str) -> tuple[int | None, int | None]:
    """Map spice words deterministically: 'mild' -> max_spice=1, 'spicy' -> min_spice=3."""
    if _MILD_RE.search(text):
        return None, 1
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
    """Serialize and trim a tool result so each LLM call stays well under token limits."""
    text = json.dumps(payload, ensure_ascii=False)
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + "...(truncated)"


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
