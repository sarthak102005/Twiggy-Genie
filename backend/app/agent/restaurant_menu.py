"""Deterministic restaurant-menu browse resolver (0 LLM calls, works in no-LLM mode)."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any


def _norm_rest(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _find_restaurants_file() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "data" / "restaurants.json"
        if cand.exists():
            return cand
    return None


@lru_cache(maxsize=1)
def _load_restaurants() -> tuple[dict[str, Any], ...]:
    path = _find_restaurants_file()
    if path is None:
        return ()
    return tuple(json.loads(path.read_text(encoding="utf-8")))


_BROWSE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\s*(?:show\s+me|show|browse|open)\s+(.+?)\s*(?:menu)?\s*[.!?]*$", re.I),
    re.compile(r"^\s*(?:menu\s+(?:of|for|at)|items\s+from|options\s+from)\s+(.+?)\s*[.!?]*$", re.I),
    re.compile(r"^\s*(?:what\s+does|what\s+do)\s+(.+?)\s+(?:have|serve|offer)\s*[.!?]*$", re.I),
    re.compile(r"^\s*(.+?)\s+(?:ka\s+menu|menu)\s*[.!?]*$", re.I),
)


def resolve_restaurant_by_name_or_id(query: str) -> dict[str, Any] | None:
    """Resolve a restaurant by exact ID or normalised name (case, spacing, number tolerant)."""
    raw = (query or "").strip()
    if not raw:
        return None
    norm_q = _norm_rest(raw)
    if not norm_q:
        return None

    restaurants = _load_restaurants()
    # 1. Exact ID match (e.g. R073)
    for r in restaurants:
        if str(r.get("id") or "").strip().lower() == raw.lower():
            return r
    # 2. Exact normalised name match
    for r in restaurants:
        if _norm_rest(str(r.get("name") or "")) == norm_q:
            return r
    return None


def extract_restaurant_browse(text: str) -> dict[str, Any] | None:
    """Return the matched restaurant dict when `text` is a restaurant-menu browse request.

    Returns None for explicit dish orders like 'paneer from Tadka Cafe 73'.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return None

    # Explicit '<dish> from <restaurant>' (except 'items from X' / 'options from X') is an ORDER.
    low = cleaned.lower()
    if " from " in low and not re.match(r"^\s*(?:items|options|dishes)\s+from\s+", low):
        return None

    for pat in _BROWSE_PATTERNS:
        m = pat.match(cleaned)
        if m:
            cand = m.group(1).strip()
            found = resolve_restaurant_by_name_or_id(cand)
            if found is not None:
                return found

    # Bare restaurant name/ID alone (e.g. "Tadka Cafe 73" or "R073")
    return resolve_restaurant_by_name_or_id(cleaned)
