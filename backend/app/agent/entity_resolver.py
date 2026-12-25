"""Deterministic requested-entity resolver for Twiggy Genie.

Runs BEFORE the LLM in code (zero LLM calls):
- Extracts *hard terms* from user text: restaurant names/IDs, cuisines, and
  catalog dish terms (ignoring soft words like "light", "lunch", "dinner",
  diet words, allergen words, and budget words).
- Normalizes common Indian food spelling variants (e.g. biriyani/briyani -> biryani,
  panner -> paneer, chiken -> chicken).
- Checks each hard term against the catalog in the caller's city, diet, and
  allergen scope using the exact same `is_dish_safe` / `normalize_city` policy.
- Distinguishes "not_in_catalog" (doesn't exist in this city at all) from
  "blocked_by_constraints" (exists in this city, but blocked by diet/allergens).
- When unsure (or if catalog files aren't accessible), returns [] so the model proceeds.
"""

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from app.core.errors import TwiggyError
from app.services.policy import is_dish_safe, normalize_city


def _resolve_data_dir() -> Path | None:
    """Locate the dataset directory independently of the current working directory."""
    env_dir = os.getenv("TWIGGY_DATA_DIR")
    candidates: list[Path] = []
    if env_dir:
        candidates.append(Path(env_dir))
    here = Path(__file__).resolve()
    # backend/app/agent/entity_resolver.py -> repo_root/data (parents[3]/data)
    for parent in here.parents:
        candidates.append(parent / "data")
    for cand in candidates:
        if (cand / "restaurants.json").is_file() and (cand / "dishes.json").is_file():
            return cand
    return None


# Words ignored when extracting hard dish/restaurant terms.
_SOFT_AND_FILTER_WORDS: frozenset[str] = frozenset(
    {
        # Soft meal / filler words
        "a", "an", "the", "me", "my", "i", "am", "is", "are", "for", "of", "to",
        "in", "on", "with", "and", "or", "some", "any", "get", "give", "order",
        "want", "need", "like", "please", "karo", "chahiye", "something", "anything",
        "nice", "good", "tasty", "yummy", "light", "heavy", "quick", "fresh", "hot",
        "cold", "lunch", "dinner", "breakfast", "brunch", "snack", "snacks", "meal",
        "food", "dish", "dishes", "option", "options", "office", "home", "party",
        "two", "three", "four", "five", "one", "spicy", "mild", "sweet", "tikha",
        "whatever", "they", "recommend", "best", "top", "popular", "menu", "from",
        "under", "below", "within", "max", "budget", "at", "most", "less", "than",
        "rs", "inr", "free", "without", "no", "avoid", "allergic", "allergy", "near",
        # Diet words
        "veg", "vegetarian", "nonveg", "non-veg", "jain", "eggetarian",
        # Allergen words
        "dairy", "milk", "gluten", "soy", "soya", "peanut", "peanuts",
        "tree", "nut", "nuts", "egg", "eggs", "shellfish",
    }
)

_SPELLING_VARIANTS: dict[str, str] = {
    "biriyani": "biryani",
    "briyani": "biryani",
    "birani": "biryani",
    "biryanis": "biryani",
    "biriyanis": "biryani",
    "panner": "paneer",
    "panir": "paneer",
    "panneer": "paneer",
    "chiken": "chicken",
    "chikn": "chicken",
    "dossa": "dosa",
    "dosai": "dosa",
    "parota": "paratha",
    "prata": "paratha",
    "paratta": "paratha",
    "chines": "chinese",
    "chineese": "chinese",
    "deserts": "dessert",
    "desert": "dessert",
}

_CUISINE_SYNONYMS: dict[str, str] = {
    "biryani": "Biryani",
    "chinese": "Chinese",
    "dessert": "Desserts",
    "desserts": "Desserts",
    "healthy": "Healthy",
    "north indian": "North Indian",
    "seafood": "Seafood",
    "south indian": "South Indian",
    "street food": "Street Food",
}

_FROM_RESTAURANT_RE = re.compile(
    r"\bfrom\s+([A-Za-z][A-Za-z0-9'& -]{1,40}?)"
    r"(?=[,.!?]|$|\s+(?:for|under|below|with|without|please|and)\b)",
    re.IGNORECASE,
)
_REST_ID_RE = re.compile(r"\b(R\d{3})\b", re.IGNORECASE)


@dataclass(frozen=True)
class HardTerm:
    """A concrete restaurant, cuisine, or dish requested by the user."""

    kind: Literal["restaurant", "cuisine", "dish"]
    value: str
    label: str
    # Populated by find_missing_hard_terms:
    reason: Literal["not_in_catalog", "blocked_by_constraints"] = "not_in_catalog"


@lru_cache(maxsize=1)
def _load_catalog() -> tuple[
    list[dict[str, Any]], list[dict[str, Any]], dict[str, list[dict[str, Any]]]
]:
    data_dir = _resolve_data_dir()
    if data_dir is None:
        return [], [], {}
    rests = json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((data_dir / "dishes.json").read_text(encoding="utf-8"))
    dishes_by_rest: dict[str, list[dict[str, Any]]] = {}
    for d in dishes:
        dishes_by_rest.setdefault(d["restaurant_id"], []).append(d)
    return rests, dishes, dishes_by_rest


@lru_cache(maxsize=1)
def _build_vocabulary() -> tuple[list[str], list[str], dict[str, str]]:
    rests, dishes, _ = _load_catalog()
    rest_names = sorted({r["name"] for r in rests}, key=len, reverse=True)
    dish_bases = sorted(
        {d["name"].split("(")[0].strip().lower() for d in dishes}, key=len, reverse=True
    )
    rest_by_name_lower = {r["name"].lower(): r["name"] for r in rests}
    return rest_names, dish_bases, rest_by_name_lower


def _singularize_token(tok: str) -> str:
    tok = _SPELLING_VARIANTS.get(tok, tok)
    if len(tok) > 4 and tok.endswith("s") and tok not in {"noodles", "desserts", "sprouts"}:
        tok = tok[:-1]
    return _SPELLING_VARIANTS.get(tok, tok)


def _normalize_text_for_match(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    tokens = [_singularize_token(t) for t in cleaned.split() if t]
    return " ".join(tokens)


_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:apart\s+from|other\s+than|except(?:\s+for)?|besides|instead\s+of|not|no|without|"
    r"excluding)\s+"
    r"(?:a\s+|an\s+|the\s+|any\s+)?([a-z][a-z\s]{1,28}?)"
    r"(?=\s*(?:,|;|\.|and\b|or\b|but\b|with\b|under\b|above\b|below\b|in\b|for\b|at\b|"
    r"same\b|spicy\b|mild\b|dish\b|option|\?|$))",
    re.IGNORECASE,
)
_NEGATION_HINGLISH_RE = re.compile(
    r"\b([a-z][a-z\s]{1,24}?)\s+"
    r"(?:ke\s+alawa|ke\s+bina|ko\s+chhod\s+ke|chhod\s+ke|chhodke|nahi|nahin)\b",
    re.IGNORECASE,
)
_NON_DISH_NEGATION_WORDS: frozenset[str] = frozenset(
    {
        "peanut", "peanuts", "dairy", "milk", "gluten", "soy", "soya", "egg", "eggs",
        "shellfish", "nut", "nuts", "tree", "spice", "spicy", "budget", "limit",
        "minimum", "min", "time", "eta", "sugar", "salt", "oil", "veg", "nonveg",
        "that", "this", "it", "any", "more", "less", "same", "something", "anything",
    }
)


def extract_excluded_terms(text: str) -> list[str]:
    """Extract turn-level excluded dish terms from English/Hinglish negations.

    Supports: 'other than X', 'except X', 'not X', 'no X', 'instead of X', 'without X',
    and Hinglish 'X ke alawa', 'X nahi', 'X ko chhod ke'.
    """
    raw = (text or "").strip()
    if not raw:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for pat in (_NEGATION_PREFIX_RE, _NEGATION_HINGLISH_RE):
        for m in pat.finditer(raw):
            phrase = _normalize_text_for_match(m.group(1))
            if not phrase:
                continue
            words = [w for w in phrase.split() if w not in _NON_DISH_NEGATION_WORDS]
            if not words:
                continue
            term = " ".join(words[-2:]) if len(words) >= 2 else words[0]
            if term not in seen and term not in _SOFT_AND_FILTER_WORDS:
                seen.add(term)
                found.append(term)
    return found


def extract_hard_terms(user_text: str) -> list[HardTerm]:
    """Extract concrete restaurant, cuisine, and catalog dish terms from user text."""
    text = (user_text or "").strip()
    if not text:
        return []
    text_lower = text.lower()
    norm_text = _normalize_text_for_match(text)
    rest_names, dish_bases, _ = _build_vocabulary()
    if not rest_names and not dish_bases:
        # Catalog unavailable — let the model proceed instead of guessing.
        return []
    terms: list[HardTerm] = []
    seen: set[tuple[str, str]] = set()
    excluded = set(extract_excluded_terms(text))

    def _is_excluded(val: str) -> bool:
        nv = _normalize_text_for_match(val)
        return any(ex == nv or ex in nv.split() or ex in nv for ex in excluded)

    def _add(kind: Literal["restaurant", "cuisine", "dish"], value: str, label: str) -> None:
        if _is_excluded(value):
            return
        key = (kind, value.lower())
        if key not in seen:
            seen.add(key)
            terms.append(HardTerm(kind=kind, value=value, label=label))

    # 1. Explicit restaurant ID (e.g. R007, R111)
    for m in _REST_ID_RE.finditer(text):
        rid = m.group(1).upper()
        _add("restaurant", rid, rid)

    # 2. Known restaurant names in text
    matched_rest_name = False
    for rname in rest_names:
        if rname.lower() in text_lower:
            _add("restaurant", rname, rname)
            matched_rest_name = True
            break

    # 3. "from <Name>" restaurant reference (catches nonexistent names like "Spice House 7")
    if not matched_rest_name:
        m = _FROM_RESTAURANT_RE.search(text)
        if m:
            candidate = m.group(1).strip()
            cand_words = [w.lower() for w in candidate.split()]
            if cand_words and any(w not in _SOFT_AND_FILTER_WORDS for w in cand_words):
                _add("restaurant", candidate, candidate)

    # 4. Dish phrases from catalog (longest match first, handling plurals & spelling variants)
    matched_dish_texts: list[str] = []
    for base in dish_bases:
        norm_base = _normalize_text_for_match(base)
        if norm_base and re.search(rf"\b{re.escape(norm_base)}\b", norm_text):
            _add("dish", base, base)
            matched_dish_texts.append(norm_base)

    # Also catch partial dish phrases like "chicken biryani" -> matches "hyderabadi chicken biryani"
    if not matched_dish_texts:
        raw_tokens = norm_text.split()
        content_tokens = [
            t for t in raw_tokens if t not in _SOFT_AND_FILTER_WORDS and not t.isdigit()
        ]
        if len(content_tokens) >= 2:
            for i in range(len(content_tokens) - 1):
                bigram = f"{content_tokens[i]} {content_tokens[i + 1]}"
                if any(bigram in _normalize_text_for_match(b) for b in dish_bases):
                    _add("dish", bigram, bigram)
                    matched_dish_texts.append(bigram)
                    break

    # Also catch single dish head nouns (e.g. "dosa" from "veg dosa under 400")
    if not matched_dish_texts:
        raw_tokens = norm_text.split()
        head_nouns = {
            "dosa", "biryani", "paratha", "idli", "vada", "upma", "poha", "chaat",
            "brownie", "custard", "gulab jamun", "rasmalai", "paneer", "sambar",
            "noodle", "noodles", "manchurian", "khichdi", "salad", "thali", "pulao",
            "dal", "bhature", "pav bhaji", "vada pav", "dabeli", "kathi roll",
        }
        for t in raw_tokens:
            if t in _SOFT_AND_FILTER_WORDS or t.isdigit():
                continue
            if t in head_nouns:
                _add("dish", t, t)
                matched_dish_texts.append(t)

    # 5. Cuisines (skip if already represented by a matched dish phrase)
    for syn, canon_cuisine in sorted(_CUISINE_SYNONYMS.items(), key=lambda kv: -len(kv[0])):
        norm_syn = _normalize_text_for_match(syn)
        if re.search(rf"\b{re.escape(norm_syn)}\b", norm_text):
            if any(norm_syn in dt for dt in matched_dish_texts):
                continue
            _add("cuisine", canon_cuisine, canon_cuisine)

    return terms


def _classify_term_availability(
    term: HardTerm,
    *,
    city: str,
    diet: str,
    allergens: list[str],
) -> Literal["available", "not_in_catalog", "blocked_by_constraints"]:
    """Classify a term as available, not_in_catalog, or blocked_by_constraints."""
    rests, _, dishes_by_rest = _load_catalog()
    if not rests:
        return "available"
    try:
        canon_city = normalize_city(city)
    except TwiggyError:
        return "not_in_catalog"

    city_rests = [r for r in rests if r["city"].lower() == canon_city.lower()]
    exists_in_city = False
    safe_match = False

    if term.kind == "restaurant":
        t_low = term.value.strip().lower()
        matching_rests = [
            r for r in city_rests if r["id"].lower() == t_low or r["name"].lower() == t_low
        ]
        if not matching_rests:
            return "not_in_catalog"
        exists_in_city = True
        for r in matching_rests:
            for d in dishes_by_rest.get(r["id"], []):
                if is_dish_safe(
                    diet=diet,
                    forbidden_allergens=allergens,
                    dish_veg_type=d["veg_type"],
                    jain_friendly=bool(d["jain_friendly"]),
                    dish_allergens=d.get("allergens") or [],
                ):
                    safe_match = True
                    break
    elif term.kind == "cuisine":
        c_low = term.value.strip().lower()
        for r in city_rests:
            if r["cuisine"].lower() != c_low:
                continue
            for d in dishes_by_rest.get(r["id"], []):
                exists_in_city = True
                if is_dish_safe(
                    diet=diet,
                    forbidden_allergens=allergens,
                    dish_veg_type=d["veg_type"],
                    jain_friendly=bool(d["jain_friendly"]),
                    dish_allergens=d.get("allergens") or [],
                ):
                    safe_match = True
                    break
    else:
        norm_q = _normalize_text_for_match(term.value)
        for r in city_rests:
            for d in dishes_by_rest.get(r["id"], []):
                if norm_q not in _normalize_text_for_match(d["name"]):
                    continue
                exists_in_city = True
                if is_dish_safe(
                    diet=diet,
                    forbidden_allergens=allergens,
                    dish_veg_type=d["veg_type"],
                    jain_friendly=bool(d["jain_friendly"]),
                    dish_allergens=d.get("allergens") or [],
                ):
                    safe_match = True
                    break

    if safe_match:
        return "available"
    return "blocked_by_constraints" if exists_in_city else "not_in_catalog"


def find_cities_with_dish(dish_term: str, *, exclude_city: str = "") -> list[str]:
    """Return sorted canonical city names from the catalog that serve `dish_term`."""
    rests, _, dishes_by_rest = _load_catalog()
    if not rests or not dish_term:
        return []
    norm_q = _normalize_text_for_match(dish_term)
    excl = exclude_city.strip().lower()
    cities: set[str] = set()
    for r in rests:
        city = str(r.get("city") or "")
        if not city or city.lower() == excl:
            continue
        for d in dishes_by_rest.get(r["id"], []):
            if norm_q in _normalize_text_for_match(str(d.get("name") or "")):
                cities.add(city)
                break
    return sorted(cities)


def find_missing_hard_terms(
    user_text: str,
    *,
    city: str,
    diet: str,
    allergens: list[str],
) -> list[HardTerm]:
    """Return hard terms from `user_text` with NO safe match, tagged with their exact reason."""
    terms = extract_hard_terms(user_text)
    missing: list[HardTerm] = []
    for t in terms:
        status = _classify_term_availability(t, city=city, diet=diet, allergens=allergens)
        if status != "available":
            missing.append(HardTerm(kind=t.kind, value=t.value, label=t.label, reason=status))
    return missing
