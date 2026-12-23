"""Closed enums and domain constants shared across services, API, and MCP."""

from enum import StrEnum


class Diet(StrEnum):
    """Supported user diets (unknown values are rejected — fail closed)."""

    VEG = "veg"
    EGGETARIAN = "eggetarian"
    JAIN = "jain"
    NONVEG = "nonveg"


class VegType(StrEnum):
    """Dish veg_type classification from the dataset."""

    VEG = "veg"
    EGG = "egg"
    NONVEG = "nonveg"


class Allergen(StrEnum):
    """Closed allergen enum (unknown values are rejected — fail closed)."""

    DAIRY = "dairy"
    GLUTEN = "gluten"
    SOY = "soy"
    PEANUT = "peanut"
    TREE_NUT = "tree_nut"
    EGG = "egg"
    SHELLFISH = "shellfish"


class OrderStatus(StrEnum):
    """Simulated order lifecycle stages."""

    PLACED = "PLACED"
    ACCEPTED = "ACCEPTED"
    PREPARING = "PREPARING"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class ErrorCode(StrEnum):
    """Stable error codes returned by REST and MCP tool results."""

    ALLERGEN_BLOCKED = "ALLERGEN_BLOCKED"
    DIET_BLOCKED = "DIET_BLOCKED"
    OVER_BUDGET_CAP = "OVER_BUDGET_CAP"
    RESTAURANT_CLOSED = "RESTAURANT_CLOSED"
    DIFFERENT_RESTAURANT = "DIFFERENT_RESTAURANT"
    EMPTY_CART = "EMPTY_CART"
    HIGH_VALUE_ACK_REQUIRED = "HIGH_VALUE_ACK_REQUIRED"
    CONFIRMATION_INVALID = "CONFIRMATION_INVALID"
    CONFIRMATION_EXPIRED = "CONFIRMATION_EXPIRED"
    CART_CHANGED = "CART_CHANGED"
    NOT_CANCELLABLE = "NOT_CANCELLABLE"
    NOT_FOUND = "NOT_FOUND"
    OUT_OF_DELIVERY_AREA = "OUT_OF_DELIVERY_AREA"
    INVALID_INPUT = "INVALID_INPUT"


ALL_CITIES: tuple[str, ...] = (
    "Bengaluru",
    "Chennai",
    "Delhi",
    "Hyderabad",
    "Mumbai",
    "Pune",
)

HIGH_VALUE_THRESHOLD_INR: int = 2000
MAX_ITEM_QUANTITY: int = 20
MAX_DELIVERY_DISTANCE_KM: float = 50.0
SESSION_COOKIE_NAME: str = "twiggy_session"
