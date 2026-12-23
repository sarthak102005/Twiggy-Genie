"""Pure deterministic policy module for Twiggy Genie.

All safety checks live here — no database, no network, no LLM calls.
Fails closed on unknown diet or allergen values.
"""

import math
from datetime import datetime, time

from app.core.constants import (
    ALL_CITIES,
    MAX_DELIVERY_DISTANCE_KM,
    Allergen,
    Diet,
    ErrorCode,
    VegType,
)
from app.core.errors import TwiggyError

VALID_DIETS: frozenset[str] = frozenset(d.value for d in Diet)
VALID_ALLERGENS: frozenset[str] = frozenset(a.value for a in Allergen)

CITY_ALIASES: dict[str, str] = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "chennai": "Chennai",
    "madras": "Chennai",
    "maa": "Chennai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "gurugram": "Delhi",
    "gurgaon": "Delhi",
    "del": "Delhi",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
    "secunderabad": "Hyderabad",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "bom": "Mumbai",
    "pune": "Pune",
    "poona": "Pune",
    "pnq": "Pune",
}


def normalize_city(city: str) -> str:
    """Normalize city input (trim, casefold, alias map); reject unknown cities (fail closed)."""
    cleaned = " ".join((city or "").strip().split()).casefold()
    canonical = CITY_ALIASES.get(cleaned)
    if canonical is not None:
        return canonical
    supported = ", ".join(ALL_CITIES)
    raise TwiggyError(
        ErrorCode.INVALID_INPUT,
        f"Unsupported city '{city}'. Supported cities: {supported}.",
        f"Choose one of the six supported cities: {supported}.",
        status_code=422,
    )


def validate_diet(diet: str) -> str:
    """Validate and normalize diet enum; reject unknown values (fail closed)."""
    normalized = diet.strip().lower()
    if normalized not in VALID_DIETS:
        raise TwiggyError(
            ErrorCode.INVALID_INPUT,
            f"Unsupported diet '{diet}'.",
            f"Choose one of: {', '.join(sorted(VALID_DIETS))}.",
            status_code=422,
        )
    return normalized


def validate_allergens(allergens: list[str] | None) -> list[str]:
    """Validate and normalize a list of allergen names; reject unknown values (fail closed)."""
    if not allergens:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in allergens:
        normalized = raw.strip().lower()
        if normalized not in VALID_ALLERGENS:
            raise TwiggyError(
                ErrorCode.INVALID_INPUT,
                f"Unsupported allergen '{raw}'.",
                f"Valid allergens: {', '.join(sorted(VALID_ALLERGENS))}.",
                status_code=422,
            )
        if normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return sorted(result)


def merge_allergens(profile_allergens: list[str], extra_allergens: list[str] | None) -> list[str]:
    """Combine profile and session allergens (session can only tighten, never relax)."""
    p = validate_allergens(profile_allergens)
    e = validate_allergens(extra_allergens)
    return sorted(set(p) | set(e))


def is_diet_allowed(diet: str, dish_veg_type: str, jain_friendly: bool) -> bool:
    """Return True if a dish satisfies the caller's diet."""
    d = validate_diet(diet)
    v = dish_veg_type.strip().lower()
    if d == Diet.NONVEG.value:
        return True
    if d == Diet.EGGETARIAN.value:
        return v in {VegType.VEG.value, VegType.EGG.value}
    if d == Diet.VEG.value:
        return v == VegType.VEG.value
    if d == Diet.JAIN.value:
        return v == VegType.VEG.value and bool(jain_friendly)
    return False


def blocking_allergens(dish_allergens: list[str], forbidden_allergens: list[str]) -> list[str]:
    """Return sorted intersection of dish allergens and caller's forbidden allergens."""
    forbidden = set(validate_allergens(forbidden_allergens))
    dish_set = {a.strip().lower() for a in dish_allergens}
    return sorted(dish_set & forbidden)


def is_dish_safe(
    *,
    diet: str,
    forbidden_allergens: list[str],
    dish_veg_type: str,
    jain_friendly: bool,
    dish_allergens: list[str],
) -> bool:
    """Return True if a dish passes both diet and allergen checks."""
    if not is_diet_allowed(diet, dish_veg_type, jain_friendly):
        return False
    return len(blocking_allergens(dish_allergens, forbidden_allergens)) == 0


def check_dish_allowed_or_raise(
    *,
    dish_name: str,
    diet: str,
    forbidden_allergens: list[str],
    dish_veg_type: str,
    jain_friendly: bool,
    dish_allergens: list[str],
) -> None:
    """Raise DIET_BLOCKED or ALLERGEN_BLOCKED if the dish is unsafe for the caller."""
    if not is_diet_allowed(diet, dish_veg_type, jain_friendly):
        raise TwiggyError(
            ErrorCode.DIET_BLOCKED,
            f"'{dish_name}' is not allowed for your '{diet}' diet.",
            "Choose a dish matching your diet profile.",
            status_code=400,
        )
    blocked = blocking_allergens(dish_allergens, forbidden_allergens)
    if blocked:
        names = ", ".join(blocked)
        raise TwiggyError(
            ErrorCode.ALLERGEN_BLOCKED,
            f"'{dish_name}' contains blocked allergen(s): {names}.",
            "Ask for an alternative dish without those allergens.",
            status_code=400,
        )


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two coordinates."""
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def compute_eta_minutes(
    *,
    max_prep_minutes: int,
    rest_lat: float,
    rest_lng: float,
    user_lat: float,
    user_lng: float,
    speed_kmh: float = 25.0,
) -> int:
    """ETA = max prep minutes in cart + ceil(haversine_km / 25 * 60)."""
    dist_km = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    travel_min = math.ceil((dist_km / speed_kmh) * 60.0)
    return int(max_prep_minutes) + int(travel_min)


def is_within_open_hours(open_hours: str, current_dt: datetime) -> bool:
    """Check whether current_dt's local time falls inside an 'HH:MM-HH:MM' window.

    Supports overnight ranges that wrap midnight (e.g. '18:00-02:00').
    """
    try:
        start_s, end_s = open_hours.strip().split("-", 1)
        sh, sm = (int(x) for x in start_s.split(":", 1))
        eh, em = (int(x) for x in end_s.split(":", 1))
        start_t = time(sh, sm)
        end_t = time(eh, em)
    except (ValueError, TypeError):
        return False

    now_t = current_dt.time()
    if start_t <= end_t:
        return start_t <= now_t < end_t
    # Overnight wrap (e.g. 18:00 -> 02:00)
    return now_t >= start_t or now_t < end_t


def check_restaurant_open_or_raise(
    *,
    restaurant_name: str,
    is_open: bool,
    open_hours: str,
    enforce_open_hours: bool = False,
    now_dt: datetime | None = None,
) -> None:
    """Raise RESTAURANT_CLOSED if is_open is False (or outside open_hours when enforced)."""
    if not is_open:
        raise TwiggyError(
            ErrorCode.RESTAURANT_CLOSED,
            f"'{restaurant_name}' is currently closed.",
            "Choose an open restaurant instead.",
            status_code=400,
        )
    if enforce_open_hours and now_dt is not None:
        if not is_within_open_hours(open_hours, now_dt):
            raise TwiggyError(
                ErrorCode.RESTAURANT_CLOSED,
                f"'{restaurant_name}' is outside its operating hours ({open_hours}).",
                "Try a restaurant that is currently open.",
                status_code=400,
            )


def check_budget_cap_or_raise(total: int, budget_cap: int | None) -> None:
    """Raise OVER_BUDGET_CAP if a hard session budget_cap is exceeded."""
    if budget_cap is not None and total > budget_cap:
        raise TwiggyError(
            ErrorCode.OVER_BUDGET_CAP,
            f"Cart total ₹{total} exceeds your budget cap of ₹{budget_cap}.",
            "Remove items, lower quantities, or choose a cheaper dish.",
            status_code=400,
        )


def check_delivery_area_or_raise(
    *,
    restaurant_name: str,
    restaurant_city: str,
    user_city: str,
    rest_lat: float,
    rest_lng: float,
    user_lat: float,
    user_lng: float,
    max_distance_km: float = MAX_DELIVERY_DISTANCE_KM,
) -> None:
    """Reject restaurants outside the caller's city or beyond the max delivery distance."""
    canon_rest_city = normalize_city(restaurant_city)
    canon_user_city = normalize_city(user_city)
    if canon_rest_city != canon_user_city:
        raise TwiggyError(
            ErrorCode.OUT_OF_DELIVERY_AREA,
            f"'{restaurant_name}' is in {canon_rest_city}, outside your city ({canon_user_city}).",
            "Search for restaurants in your delivery city instead.",
            status_code=400,
        )
    dist_km = haversine_km(rest_lat, rest_lng, user_lat, user_lng)
    if dist_km > max_distance_km:
        raise TwiggyError(
            ErrorCode.OUT_OF_DELIVERY_AREA,
            (
                f"'{restaurant_name}' is {dist_km:.1f} km away, beyond the "
                f"{max_distance_km:.0f} km delivery limit."
            ),
            "Choose a closer restaurant in your delivery area.",
            status_code=400,
        )
