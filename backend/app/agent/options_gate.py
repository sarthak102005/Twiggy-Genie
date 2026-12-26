"""Single choke point for emitting SSE `options` cards.

All option card emissions in `graph.py` MUST go through `emit_options(ctx, opts)`.
This guarantees:
1. Every card is enriched from the catalog by `dish_id` so `name`, `restaurant_name`,
   `price`, `spice_level`, `eta_minutes`, `rating`, and `allergens` are always present.
2. Cards violating ANY active filter (diet, profile/session allergen exclusions,
   required/include allergens, price range, ETA cap, spice range, excluded terms,
   sweet/savoury) are dropped.
3. Dishes named in the reply (matched by normalised name) and dishes currently in
   the cart are included and enriched without dropping valid alternatives.
4. If nothing survives filtering, emits an empty list (`[]`) rather than stale cards
   from earlier in the turn.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from app.services.policy import is_dish_safe

EventEmitter = Callable[[str, dict[str, Any]], Awaitable[None]]

_PARENS_RE = re.compile(r"\([^)]*\)")
_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")


def normalize_dish_name(name: str) -> str:
    """Normalize a dish name for reply matching (strip suffixes, case, punctuation)."""
    cleaned = _PARENS_RE.sub(" ", (name or "").lower())
    cleaned = _PUNCT_RE.sub(" ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _find_data_dir() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "data"
        if (cand / "dishes.json").exists() and (cand / "restaurants.json").exists():
            return cand
    return None


@lru_cache(maxsize=1)
def load_catalog_index() -> dict[str, dict[str, Any]]:
    """Load dish_id -> full enrichment metadata from data/dishes.json + restaurants.json."""
    data_dir = _find_data_dir()
    if data_dir is None:
        return {}
    restaurants: dict[str, dict[str, Any]] = {}
    for r in json.loads((data_dir / "restaurants.json").read_text(encoding="utf-8")):
        rid = str(r.get("id") or "")
        if rid:
            restaurants[rid] = r
    index: dict[str, dict[str, Any]] = {}
    for d in json.loads((data_dir / "dishes.json").read_text(encoding="utf-8")):
        did = str(d.get("id") or "")
        if not did:
            continue
        rid = str(d.get("restaurant_id") or "")
        rest = restaurants.get(rid) or {}
        index[did] = {
            "dish_id": did,
            "name": str(d.get("name") or ""),
            "restaurant_id": rid,
            "restaurant_name": str(rest.get("name") or ""),
            "cuisine": str(rest.get("cuisine") or ""),
            "price": int(d.get("price") or 0),
            "spice_level": int(d.get("spice_level") if d.get("spice_level") is not None else 0),
            "rating": float(d.get("rating") if d.get("rating") is not None else 0.0),
            "prep_minutes": int(d.get("prep_minutes") or 0),
            "allergens": [str(a).lower() for a in (d.get("allergens") or [])],
            "veg_type": str(d.get("veg_type") or ""),
            "jain_friendly": bool(d.get("jain_friendly", False)),
            "is_open": bool(rest.get("is_open", True)),
            "city": str(rest.get("city") or ""),
        }
    return index


@dataclass
class OptionsContext:
    """Minimal per-turn context needed to enrich, filter, and sync option cards."""

    emit: EventEmitter
    diet: str = "veg"
    excluded_allergens: tuple[str, ...] = ()
    required_allergens: tuple[str, ...] = ()
    required_allergens_mode: Literal["all", "any"] = "all"
    min_price: int | None = None
    max_price: int | None = None
    max_eta_min: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    excluded_terms: tuple[str, ...] = ()
    sweet_only: bool = False
    exclude_sweets: bool = False
    cart: dict[str, Any] | None = None
    include_cart: bool = False
    reply_text: str = ""
    candidate_pool: list[dict[str, Any]] = field(default_factory=list)
    max_options: int = 5
    bypass_caps: bool = False
    catalog_by_id: dict[str, dict[str, Any]] | None = None
    default_eta: int | None = None


def _enrich_card(
    raw: dict[str, Any],
    catalog_by_id: dict[str, dict[str, Any]],
    candidate_by_id: dict[str, dict[str, Any]],
    default_eta: int | None = None,
) -> dict[str, Any]:
    did = str(raw.get("dish_id") or raw.get("id") or "")
    cat = catalog_by_id.get(did) or {}
    cand = candidate_by_id.get(did) or {}

    name = str(raw.get("name") or cand.get("name") or cat.get("name") or "")
    rest_id = str(
        raw.get("restaurant_id") or cand.get("restaurant_id") or cat.get("restaurant_id") or ""
    )
    rest_name = str(
        raw.get("restaurant_name")
        or cand.get("restaurant_name")
        or cat.get("restaurant_name")
        or ""
    )
    cuisine = str(raw.get("cuisine") or cand.get("cuisine") or cat.get("cuisine") or "")

    price_val = raw.get("price")
    if price_val is None:
        price_val = raw.get("unit_price")
    if price_val is None:
        price_val = cand.get("price")
    if price_val is None:
        price_val = cat.get("price", 0)

    spice_val = raw.get("spice_level")
    if spice_val is None:
        spice_val = cand.get("spice_level")
    if spice_val is None:
        spice_val = cat.get("spice_level")

    eta_val = raw.get("eta_minutes")
    if eta_val is None:
        eta_val = cand.get("eta_minutes")
    if eta_val is None:
        eta_val = default_eta
    if eta_val is None and cat.get("prep_minutes"):
        eta_val = int(cat["prep_minutes"])

    rating_val = raw.get("rating")
    if rating_val is None:
        rating_val = cand.get("rating")
    if rating_val is None:
        rating_val = cat.get("rating")

    allergens_raw = raw.get("allergens")
    if allergens_raw is None:
        allergens_raw = cand.get("allergens")
    if allergens_raw is None:
        allergens_raw = cat.get("allergens")
    allergens = [str(a).lower() for a in (allergens_raw or [])]

    enriched: dict[str, Any] = {
        "dish_id": did,
        "name": name,
        "restaurant_id": rest_id,
        "restaurant_name": rest_name,
        "price": int(price_val or 0),
        "spice_level": int(spice_val) if spice_val is not None else 0,
        "eta_minutes": int(eta_val) if eta_val is not None else 0,
        "rating": float(rating_val) if rating_val is not None else 0.0,
        "allergens": allergens,
    }
    if cuisine:
        enriched["_cuisine"] = cuisine
    veg_type = raw.get("veg_type") or cand.get("veg_type") or cat.get("veg_type")
    if veg_type:
        enriched["_veg_type"] = str(veg_type)
    if "jain_friendly" in raw or "jain_friendly" in cat:
        enriched["_jain_friendly"] = bool(
            raw.get("jain_friendly") if "jain_friendly" in raw else cat.get("jain_friendly", False)
        )
    return enriched


def _strip_internal(card: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in card.items() if not k.startswith("_")}


def card_passes_filters(card: dict[str, Any], ctx: OptionsContext) -> bool:
    """Return True iff the enriched card satisfies every active filter in `ctx`."""
    dish_allergens = {str(a).lower() for a in (card.get("allergens") or [])}
    excluded = {str(a).lower() for a in (ctx.excluded_allergens or ())}

    # Safety rules ALWAYS apply (even when bypass_caps=True for cap explanations).
    if dish_allergens & excluded:
        return False
    veg_type = card.get("_veg_type")
    if veg_type:
        if not is_dish_safe(
            diet=ctx.diet or "veg",
            forbidden_allergens=list(excluded),
            dish_veg_type=str(veg_type),
            jain_friendly=bool(card.get("_jain_friendly", False)),
            dish_allergens=list(dish_allergens),
        ):
            return False

    # Required / include allergens ALWAYS apply.
    req = [str(a).lower() for a in (ctx.required_allergens or ())]
    if req:
        if ctx.required_allergens_mode == "any":
            if not (set(req) & dish_allergens):
                return False
        else:
            if not set(req).issubset(dish_allergens):
                return False

    # Turn-level negated dish terms ALWAYS apply.
    name_l = str(card.get("name") or "").lower()
    if ctx.excluded_terms and any(ex.lower() in name_l for ex in ctx.excluded_terms if ex):
        return False

    # Sweet vs savoury filter.
    cuisine_l = str(card.get("_cuisine") or card.get("cuisine") or "").strip().lower()
    if cuisine_l:
        if ctx.sweet_only and cuisine_l != "desserts":
            return False
        if ctx.exclude_sweets and cuisine_l == "desserts":
            return False

    if ctx.bypass_caps:
        return True

    price = int(card.get("price") or 0)
    if ctx.min_price is not None and price < int(ctx.min_price):
        return False
    if ctx.max_price is not None and price > int(ctx.max_price):
        return False

    eta = card.get("eta_minutes")
    if ctx.max_eta_min is not None and eta is not None and int(eta) > 0:
        if int(eta) > int(ctx.max_eta_min):
            return False

    sp = card.get("spice_level")
    if sp is not None:
        if ctx.min_spice is not None and int(sp) < int(ctx.min_spice):
            return False
        if ctx.max_spice is not None and int(sp) > int(ctx.max_spice):
            return False

    return True


def _dish_mentioned_in_reply(dish_name: str, norm_reply: str) -> bool:
    if not norm_reply or not dish_name:
        return False
    norm_name = normalize_dish_name(dish_name)
    if len(norm_name) < 3:
        return False
    return bool(re.search(rf"\b{re.escape(norm_name)}\b", norm_reply))


async def emit_options(
    ctx: OptionsContext,
    opts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Enrich, filter, sync with reply/cart, and emit SSE `options`."""
    catalog = ctx.catalog_by_id if ctx.catalog_by_id is not None else load_catalog_index()
    candidate_by_id: dict[str, dict[str, Any]] = {}
    for c in ctx.candidate_pool:
        cid = str(c.get("dish_id") or c.get("id") or "")
        if cid:
            candidate_by_id[cid] = c
    for o in opts:
        oid = str(o.get("dish_id") or o.get("id") or "")
        if oid and oid not in candidate_by_id:
            candidate_by_id[oid] = o

    # 1. Enrich and filter the provided candidate options.
    filtered: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw in opts:
        enriched = _enrich_card(raw, catalog, candidate_by_id, default_eta=ctx.default_eta)
        did = enriched["dish_id"]
        if not did or did in seen_ids:
            continue
        if not card_passes_filters(enriched, ctx):
            continue
        seen_ids.add(did)
        filtered.append(enriched)

    # 2. Ensure dishes currently in the cart appear (enriched) when requested,
    #    without removing valid alternatives.
    must_keep: list[dict[str, Any]] = []
    if ctx.include_cart and ctx.cart:
        cart_rest_id = str(ctx.cart.get("restaurant_id") or "")
        cart_rest_name = str(ctx.cart.get("restaurant_name") or "")
        cart_eta = ctx.cart.get("eta_minutes")
        for it in ctx.cart.get("items") or []:
            raw_it = {
                "dish_id": str(it.get("dish_id") or ""),
                "name": str(it.get("name") or ""),
                "restaurant_id": cart_rest_id,
                "restaurant_name": cart_rest_name,
                "price": it.get("unit_price") or it.get("line_total"),
                "spice_level": it.get("spice_level"),
                "eta_minutes": cart_eta,
                "allergens": it.get("allergens"),
                "veg_type": it.get("veg_type"),
            }
            enriched = _enrich_card(raw_it, catalog, candidate_by_id, default_eta=cart_eta)
            did = enriched["dish_id"]
            if did and did not in seen_ids and card_passes_filters(enriched, ctx):
                seen_ids.add(did)
                must_keep.append(enriched)

    # 3. Ensure dishes named in the reply (matched by normalised name) appear
    #    (enriched) without removing valid alternatives.
    if ctx.reply_text:
        norm_reply = normalize_dish_name(ctx.reply_text)
        pool = list(opts) + list(ctx.candidate_pool)
        for raw in pool:
            enriched = _enrich_card(raw, catalog, candidate_by_id, default_eta=ctx.default_eta)
            did = enriched["dish_id"]
            if not did or did in seen_ids:
                continue
            if _dish_mentioned_in_reply(enriched["name"], norm_reply):
                if card_passes_filters(enriched, ctx):
                    seen_ids.add(did)
                    must_keep.append(enriched)

    # Put must-keep (cart / reply-named) dishes first so they are never truncated past max_options.
    must_keep_ids = {m["dish_id"] for m in must_keep}
    combined = must_keep + [c for c in filtered if c["dish_id"] not in must_keep_ids]
    final = [_strip_internal(c) for c in combined[: max(0, int(ctx.max_options))]]
    await ctx.emit("options", {"options": final})
    return final
