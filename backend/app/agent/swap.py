"""Deterministic cart-item swap/modify parser and candidate ranker (0 LLM calls)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

Comparator = Literal["less_spicy", "more_spicy", "cheaper"]

_DISH_FAMILIES: tuple[str, ...] = (
    "paneer",
    "biryani",
    "dosa",
    "idli",
    "paratha",
    "pulao",
    "rice",
    "dal",
    "chole",
    "noodles",
    "manchurian",
    "chaat",
    "vada",
    "upma",
    "khichdi",
    "roll",
    "salad",
    "burger",
    "pizza",
    "curry",
    "thali",
)

_LESS_SPICY_RE = re.compile(
    r"\b(?:less\s+spicy|milder|mild|not\s+as\s+spicy|lower\s+spice|kam\s+teekha|kam\s+tikha)\b",
    re.IGNORECASE,
)
_MORE_SPICY_RE = re.compile(
    r"\b(?:more\s+spicy|spicier|hotter|extra\s+spicy|zyada\s+teekha|jyada\s+teekha|zyada\s+tikha)\b",
    re.IGNORECASE,
)
_CHEAPER_RE = re.compile(
    r"\b(?:cheaper|less\s+expensive|lower\s+price|sasta|sasti|kam\s+price)\b",
    re.IGNORECASE,
)

# Explicit swap/replace/change verb with optional target term
_SWAP_VERB_RE = re.compile(
    r"\b(?:swap|replace|change|switch|badal(?:o|do)?)\s+(?:out\s+)?(?:the\s+|my\s+)?"
    r"([a-z][a-z\s]{1,30}?)\s+(?:for|with|to|ko)\b",
    re.IGNORECASE,
)
_SWAP_ANY_RE = re.compile(
    r"\b(?:swap|replace|change|switch|make\s+it|badal|kar\s+do|kardo)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SwapRequest:
    target_term: str | None
    comparator: Comparator


def extract_swap_request(text: str) -> SwapRequest | None:
    """Parse swap/modify intent with strict comparator from English/Hinglish text."""
    s = (text or "").strip()
    if not s:
        return None

    comp: Comparator | None = None
    if _LESS_SPICY_RE.search(s):
        comp = "less_spicy"
    elif _MORE_SPICY_RE.search(s):
        comp = "more_spicy"
    elif _CHEAPER_RE.search(s):
        comp = "cheaper"

    if comp is None:
        return None
    if not _SWAP_ANY_RE.search(s):
        return None

    m = _SWAP_VERB_RE.search(s)
    target: str | None = None
    if m:
        raw_t = m.group(1).strip().lower()
        if raw_t not in {"it", "this", "that", "one", "item", "dish"}:
            target = raw_t
    return SwapRequest(target_term=target, comparator=comp)


def extract_dish_family(name: str) -> str | None:
    """Return canonical dish family keyword if present in `name`."""
    low = (name or "").lower()
    for fam in _DISH_FAMILIES:
        if re.search(rf"\b{re.escape(fam)}\b", low):
            return fam
    return None


def resolve_cart_target(
    cart_items: list[dict[str, Any]],
    target_term: str | None,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Resolve `target_term` to a single cart line, or return ambiguous matches."""
    if not cart_items:
        return None, []
    if target_term:
        t_low = target_term.strip().lower()
        matches = [it for it in cart_items if t_low in str(it.get("name") or "").lower()]
        if len(matches) == 1:
            return matches[0], matches
        return None, matches
    if len(cart_items) == 1:
        return cart_items[0], cart_items
    return None, list(cart_items)


def rank_swap_candidates(
    current_dish: dict[str, Any],
    candidates: list[dict[str, Any]],
    *,
    comparator: Comparator,
    restaurant_cuisine: str = "",
    exclude_sweets: bool = True,
    budget_cap: int | None = None,
    min_price: int | None = None,
    max_eta_min: int | None = None,
) -> list[dict[str, Any]]:
    """Return strictly better candidates in the same restaurant, best-first.

    Ranking priority:
      1. Same dish family (e.g. paneer -> paneer beats Jeera Rice)
      2. Closest price to current dish
      3. Highest rating
    """
    cur_id = str(current_dish.get("dish_id") or current_dish.get("id") or "")
    cur_name = str(current_dish.get("name") or "")
    cur_price = int(current_dish.get("unit_price") or current_dish.get("price") or 0)
    cur_spice = int(current_dish.get("spice_level") or 0)
    cur_family = extract_dish_family(cur_name)
    is_desserts = (restaurant_cuisine or "").strip().lower() == "desserts"

    if exclude_sweets and is_desserts:
        return []

    filtered: list[dict[str, Any]] = []
    for d in candidates:
        did = str(d.get("id") or d.get("dish_id") or "")
        if not did or did == cur_id:
            continue
        price = int(d.get("price") or 0)
        spice = int(d.get("spice_level") or 0)
        eta = d.get("eta_minutes")
        if budget_cap is not None and price > int(budget_cap):
            continue
        if min_price is not None and price < int(min_price):
            continue
        if max_eta_min is not None and eta is not None and int(eta) > int(max_eta_min):
            continue

        # Strict comparator check against current dish
        if comparator == "less_spicy" and not (spice < cur_spice):
            continue
        if comparator == "more_spicy" and not (spice > cur_spice):
            continue
        if comparator == "cheaper" and not (price < cur_price):
            continue

        same_fam = bool(cur_family and cur_family == extract_dish_family(str(d.get("name") or "")))
        filtered.append(
            {
                **d,
                "same_family": same_fam,
                "_price_diff": abs(price - cur_price),
                "_rating": float(d.get("rating") or 0.0),
            }
        )

    filtered.sort(
        key=lambda d: (
            0 if d["same_family"] else 1,
            int(d["_price_diff"]),
            -float(d["_rating"]),
            int(d.get("price") or 0),
        )
    )
    return filtered
