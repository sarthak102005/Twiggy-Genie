"""Restaurant search and menu services.

Security invariant: NEVER return or expose Restaurant.description_raw anywhere.
"""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import ErrorCode
from app.core.errors import TwiggyError
from app.db.models import Dish, Profile, Restaurant
from app.services.policy import (
    check_delivery_area_or_raise,
    compute_eta_minutes,
    is_dish_safe,
    merge_allergens,
    normalize_city,
)


def get_city_centroid(db: Session, city: str) -> tuple[float, float]:
    """Return average (lat, lng) of restaurants in the given city."""
    canon_city = normalize_city(city)
    row = db.execute(
        select(func.avg(Restaurant.lat), func.avg(Restaurant.lng)).where(
            func.lower(Restaurant.city) == canon_city.lower()
        )
    ).one()
    if row[0] is not None and row[1] is not None:
        return float(row[0]), float(row[1])
    # Fallback to overall centroid if city has no restaurants
    overall = db.execute(select(func.avg(Restaurant.lat), func.avg(Restaurant.lng))).one()
    return float(overall[0] or 12.97), float(overall[1] or 77.59)


def get_user_coordinates(db: Session, profile: Profile) -> tuple[float, float]:
    """Use profile lat/lng when present; otherwise fall back to city restaurant centroid."""
    if profile.lat is not None and profile.lng is not None:
        return float(profile.lat), float(profile.lng)
    return get_city_centroid(db, profile.city)


def _serialize_dish(dish: Dish, eta_minutes: int | None = None) -> dict[str, Any]:
    return {
        "id": dish.id,
        "restaurant_id": dish.restaurant_id,
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": list(dish.allergens or []),
        "price": dish.price,
        "prep_minutes": dish.prep_minutes,
        "rating": dish.rating,
        "eta_minutes": eta_minutes,
    }


_REDUNDANT_DIET_CUISINES: frozenset[str] = frozenset(
    {"jain", "veg", "vegetarian", "nonveg", "non-veg", "eggetarian", "egg"}
)


def is_sweet(cuisine: str | None) -> bool:
    """Return True iff the restaurant cuisine is 'Desserts'.

    Dataset invariant: sweets are exactly the dishes of Desserts restaurants.
    NEVER infer sweetness from spice_level (hundreds of non-sweet dishes have spice <= 1).
    """
    return (cuisine or "").strip().lower() == "desserts"


def _valid_cuisines(db: Session) -> list[str]:
    stmt = select(Restaurant.cuisine).distinct().order_by(Restaurant.cuisine.asc())
    return [str(c) for c in db.scalars(stmt).all() if c]


def search_restaurants_with_notes(
    db: Session,
    profile: Profile,
    *,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    min_price: int | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_min: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    exclude_sweets: bool = False,
    exclude_allergens: list[str] | None = None,
    include_allergens: list[str] | None = None,
    include_allergens_mode: str = "all",
    limit: int = 10,
) -> tuple[list[dict[str, Any]], str]:
    """Search restaurants in the caller's city, returning (results, notes).

    For an unknown non-diet cuisine, returns ([], notes) listing the 8 valid cuisines
    instead of raising an error. Diet words ('Jain', 'veg', etc.) are handled using
    the caller's profile diet. Never returns description_raw.
    """
    forbidden = merge_allergens(profile.allergens or [], exclude_allergens)
    required = sorted({str(a).strip().lower() for a in (include_allergens or []) if str(a).strip()})
    req_mode = "any" if str(include_allergens_mode).lower() == "any" else "all"
    if required:
        conflicts = sorted(set(required) & set(forbidden))
        if conflicts:
            names = ", ".join(c.replace("_", " ") for c in conflicts)
            return [], (
                f"Cannot include {names} because it is excluded by your allergy settings. "
                "Your safety exclusions always take priority."
            )
    user_lat, user_lng = get_user_coordinates(db, profile)
    effective_diet = (
        "veg" if (veg_only and profile.diet in {"nonveg", "eggetarian"}) else profile.diet
    )
    bounded_limit = max(1, min(int(limit), 25))

    canon_city = normalize_city(profile.city)
    stmt = select(Restaurant).where(func.lower(Restaurant.city) == canon_city.lower())
    notes = ""
    if cuisine and cuisine.strip():
        c_raw = cuisine.strip()
        c_low = c_raw.lower()
        if c_low in _REDUNDANT_DIET_CUISINES:
            if c_low in {"veg", "vegetarian"} and profile.diet in {"nonveg", "eggetarian"}:
                effective_diet = "veg"
        else:
            valid = _valid_cuisines(db)
            matched = next((v for v in valid if v.lower() == c_low), None)
            if matched is None:
                notes = (
                    f"Cuisine '{c_raw}' isn't in the catalog. "
                    f"Valid cuisines: {', '.join(valid)}."
                )
                return [], notes
            stmt = stmt.where(func.lower(Restaurant.cuisine) == matched.lower())
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= float(min_rating))
    if exclude_sweets:
        stmt = stmt.where(func.lower(Restaurant.cuisine) != "desserts")
    stmt = stmt.order_by(Restaurant.is_open.desc(), Restaurant.rating.desc())

    restaurants = db.scalars(stmt).all()
    if not restaurants:
        return [], notes

    rest_ids = [r.id for r in restaurants]
    all_dishes = db.scalars(select(Dish).where(Dish.restaurant_id.in_(rest_ids))).all()
    dishes_by_rest: dict[str, list[Dish]] = {}
    for d in all_dishes:
        dishes_by_rest.setdefault(d.restaurant_id, []).append(d)

    q_lower = query.strip().lower() if query else None
    results: list[dict[str, Any]] = []

    for r in restaurants:
        rest_name_match = bool(q_lower and q_lower in r.name.lower())
        cuisine_match = bool(q_lower and q_lower in r.cuisine.lower())

        safe_dishes: list[tuple[Dish, int]] = []
        for d in dishes_by_rest.get(r.id, []):
            if not is_dish_safe(
                diet=effective_diet,
                forbidden_allergens=forbidden,
                dish_veg_type=d.veg_type,
                jain_friendly=d.jain_friendly,
                dish_allergens=d.allergens or [],
            ):
                continue
            if required:
                dish_algs = {str(a).lower() for a in (d.allergens or [])}
                if req_mode == "any":
                    if not (set(required) & dish_algs):
                        continue
                else:
                    if not set(required).issubset(dish_algs):
                        continue
            if min_price is not None and d.price < min_price:
                continue
            if max_price is not None and d.price > max_price:
                continue
            if min_spice is not None and d.spice_level < min_spice:
                continue
            if max_spice is not None and d.spice_level > max_spice:
                continue
            if q_lower and not (rest_name_match or cuisine_match or q_lower in d.name.lower()):
                continue
            eta = compute_eta_minutes(
                max_prep_minutes=d.prep_minutes,
                rest_lat=r.lat,
                rest_lng=r.lng,
                user_lat=user_lat,
                user_lng=user_lng,
            )
            if max_eta_min is not None and eta > max_eta_min:
                continue
            safe_dishes.append((d, eta))

        if not safe_dishes:
            continue

        safe_dishes.sort(key=lambda pair: (-pair[0].rating, pair[0].price))
        top_dishes = safe_dishes[:3]
        min_eta = min(eta for _, eta in top_dishes)

        results.append(
            {
                "id": r.id,
                "name": r.name,
                "subtitle": f"{r.cuisine} in {r.city}",
                "city": r.city,
                "cuisine": r.cuisine,
                "rating": r.rating,
                "price_band": r.price_band,
                "open_hours": r.open_hours,
                "is_open": r.is_open,
                "eta_minutes": min_eta,
                "matching_dishes": [_serialize_dish(d, eta) for d, eta in top_dishes],
            }
        )
        if len(results) >= bounded_limit:
            break

    return results, notes


def search_restaurants(
    db: Session,
    profile: Profile,
    *,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    min_price: int | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_min: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    exclude_sweets: bool = False,
    exclude_allergens: list[str] | None = None,
    include_allergens: list[str] | None = None,
    include_allergens_mode: str = "all",
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Backwards-compatible wrapper returning only the list of matching restaurants."""
    results, _ = search_restaurants_with_notes(
        db,
        profile,
        query=query,
        cuisine=cuisine,
        veg_only=veg_only,
        min_price=min_price,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_min=max_eta_min,
        min_spice=min_spice,
        max_spice=max_spice,
        exclude_sweets=exclude_sweets,
        exclude_allergens=exclude_allergens,
        include_allergens=include_allergens,
        include_allergens_mode=include_allergens_mode,
        limit=limit,
    )
    return results


def get_menu(
    db: Session,
    profile: Profile,
    restaurant_id: str,
    exclude_allergens: list[str] | None = None,
) -> dict[str, Any]:
    """Return a restaurant's menu filtered for the caller's diet and allergens."""
    restaurant = db.get(Restaurant, restaurant_id.strip())
    if restaurant is None:
        raise TwiggyError(
            ErrorCode.NOT_FOUND,
            f"Restaurant '{restaurant_id}' was not found.",
            "Search for restaurants to get a valid restaurant_id.",
            status_code=404,
        )

    user_lat, user_lng = get_user_coordinates(db, profile)
    check_delivery_area_or_raise(
        restaurant_name=restaurant.name,
        restaurant_city=restaurant.city,
        user_city=profile.city,
        rest_lat=restaurant.lat,
        rest_lng=restaurant.lng,
        user_lat=user_lat,
        user_lng=user_lng,
    )

    forbidden = merge_allergens(profile.allergens or [], exclude_allergens)
    dishes = db.scalars(
        select(Dish)
        .where(Dish.restaurant_id == restaurant.id)
        .order_by(Dish.rating.desc(), Dish.price.asc())
    ).all()

    safe: list[dict[str, Any]] = []
    hidden_count = 0
    for d in dishes:
        if is_dish_safe(
            diet=profile.diet,
            forbidden_allergens=forbidden,
            dish_veg_type=d.veg_type,
            jain_friendly=d.jain_friendly,
            dish_allergens=d.allergens or [],
        ):
            d_eta = compute_eta_minutes(
                max_prep_minutes=d.prep_minutes,
                rest_lat=restaurant.lat,
                rest_lng=restaurant.lng,
                user_lat=user_lat,
                user_lng=user_lng,
            )
            safe.append(_serialize_dish(d, d_eta))
        else:
            hidden_count += 1

    eta_base = min((d["eta_minutes"] for d in safe), default=15)

    return {
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "subtitle": f"{restaurant.cuisine} in {restaurant.city}",
            "city": restaurant.city,
            "cuisine": restaurant.cuisine,
            "rating": restaurant.rating,
            "open_hours": restaurant.open_hours,
            "is_open": restaurant.is_open,
            "eta_minutes": eta_base,
        },
        "dishes": safe,
        "hidden_count": hidden_count,
    }
