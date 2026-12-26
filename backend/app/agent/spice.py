"""Single source of truth for Twiggy Genie's spice vocabulary and bounds.

Rules (recorded in docs/DECISIONS.md):
- mild / not spicy / no spice / low spice / kam teekha -> 0..1 (max_spice=1)
- mildly spicy / slightly spicy / medium spicy / thoda teekha -> 2..3
- spicy / hot / fiery / tikha / teekha / mirchi / chatpata -> >= 3 (min_spice=3)
- very spicy / extra spicy / bahut teekha -> >= 4 (min_spice=4)
- spiciest / hottest / most spicy / sabse teekha -> superlative (max level in scope)
- relative ("same level", "more spicy", "less spicy") -> relative to the focus level
  (cart dish, else top card shown), clamped to 0..5.
- Sweet requests ("sweet", "dessert", "mithai", "meetha") ignore spice filters.
"""

from __future__ import annotations

import re

SPICE_MIN_BOUND = 0
SPICE_MAX_BOUND = 5
SPICE_MAX_MILD = 1
SPICE_MEDIUM_RANGE: tuple[int, int] = (2, 3)
SPICE_MIN_SPICY = 3
SPICE_MIN_VERY_SPICY = 4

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
_REL_MORE_SPICE_RE = re.compile(
    r"\b(?:more\s+spicy|spicier|hotter|thoda\s+aur\s+teekha|aur\s+teekha|aur\s+tikha|"
    r"thoda\s+aur\s+tikha)\b",
    re.IGNORECASE,
)
_REL_LESS_SPICE_RE = re.compile(
    r"\b(?:less\s+spicy|milder|kam\s+teekha|kam\s+tikha)\b",
    re.IGNORECASE,
)


def clamp_spice(val: int) -> int:
    """Clamp spice level strictly to the catalog range 0..5."""
    return max(SPICE_MIN_BOUND, min(SPICE_MAX_BOUND, int(val)))


def format_spice_label(level: int) -> str:
    """Canonical exact spice wording required on replies and templates."""
    return f"spice {clamp_spice(level)}/5"


def is_spiciest_request(text: str) -> bool:
    """Return True for superlative spice requests ('spiciest', 'hottest', 'sabse teekha')."""
    return bool(_SPICIEST_RE.search(text or ""))


def is_sweet_request(text: str) -> bool:
    """Return True when the user explicitly asks for sweets/desserts."""
    return bool(_SWEET_REQ_RE.search(text or ""))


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
        return SPICE_MEDIUM_RANGE
    if _MILD_RE.search(text):
        return None, SPICE_MAX_MILD
    if _VERY_SPICY_RE.search(text):
        return SPICE_MIN_VERY_SPICY, None
    if _SPICY_RE.search(text):
        return SPICE_MIN_SPICY, None
    return None, None
