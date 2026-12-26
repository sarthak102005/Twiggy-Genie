"""Cart management service with deterministic policy enforcement."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.constants import MAX_ITEM_QUANTITY, ErrorCode
from app.core.errors import TwiggyError
from app.db.models import Cart, CartItem, Dish, Profile, Restaurant
from app.services.catalog_service import get_user_coordinates
from app.services.policy import (
    check_budget_cap_or_raise,
    check_delivery_area_or_raise,
    check_dish_allowed_or_raise,
    check_restaurant_open_or_raise,
    compute_eta_minutes,
    merge_allergens,
    validate_allergens,
)


def get_or_create_cart(db: Session, user_id: str) -> Cart:
    """Return the user's single persistent cart, creating one if absent."""
    cart = db.scalar(select(Cart).where(Cart.user_id == user_id))
    if cart is None:
        cart = Cart(id=str(uuid.uuid4()), user_id=user_id, excluded_allergens=[], version=1)
        db.add(cart)
        db.flush()
    return cart


def _load_cart_items_with_dishes(db: Session, cart_id: str) -> list[tuple[CartItem, Dish]]:
    rows = db.execute(
        select(CartItem, Dish)
        .join(Dish, CartItem.dish_id == Dish.id)
        .where(CartItem.cart_id == cart_id)
        .order_by(Dish.name.asc())
    ).all()
    return [(item, dish) for item, dish in rows]


def build_cart_response(db: Session, profile: Profile, cart: Cart) -> dict[str, Any]:
    """Serialize a cart with computed total (item prices only), ETA, and soft warnings."""
    pairs = _load_cart_items_with_dishes(db, cart.id)
    if not pairs:
        return {
            "version": cart.version,
            "restaurant_id": None,
            "restaurant_name": None,
            "items": [],
            "total": 0,
            "eta_minutes": None,
            "budget_cap": cart.budget_cap,
            "excluded_allergens": list(cart.excluded_allergens or []),
            "warnings": [],
        }

    total = sum(dish.price * item.quantity for item, dish in pairs)
    max_prep = max(dish.prep_minutes for _, dish in pairs)
    restaurant = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    eta: int | None = None
    if restaurant is not None:
        user_lat, user_lng = get_user_coordinates(db, profile)
        eta = compute_eta_minutes(
            max_prep_minutes=max_prep,
            rest_lat=restaurant.lat,
            rest_lng=restaurant.lng,
            user_lat=user_lat,
            user_lng=user_lng,
        )

    warnings: list[str] = []
    if profile.default_budget is not None and total > profile.default_budget:
        warnings.append(
            f"Cart total ₹{total} exceeds your default profile budget of ₹{profile.default_budget}."
        )

    return {
        "version": cart.version,
        "restaurant_id": restaurant.id if restaurant else cart.restaurant_id,
        "restaurant_name": restaurant.name if restaurant else None,
        "items": [
            {
                "dish_id": dish.id,
                "name": dish.name,
                "unit_price": dish.price,
                "quantity": item.quantity,
                "line_total": dish.price * item.quantity,
                "veg_type": dish.veg_type,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens or []),
            }
            for item, dish in pairs
        ],
        "total": total,
        "eta_minutes": eta,
        "budget_cap": cart.budget_cap,
        "excluded_allergens": list(cart.excluded_allergens or []),
        "warnings": warnings,
    }


def view_cart(db: Session, profile: Profile) -> dict[str, Any]:
    """Return the authenticated user's cart summary."""
    cart = get_or_create_cart(db, profile.user_id)
    db.commit()
    return build_cart_response(db, profile, cart)


def add_to_cart(
    db: Session,
    profile: Profile,
    *,
    dish_id: str,
    quantity: int = 1,
    mode: str = "add",
    replace_cart: bool = False,
    exclude_allergens: list[str] | None = None,
    budget_cap: int | None = None,
) -> dict[str, Any]:
    """Add, set, or remove a dish in the caller's cart with full policy enforcement.

    - mode="add": increments existing quantity (default).
    - mode="set": sets exact quantity; quantity=0 removes the item.
    - Every mutation increments cart.version.
    - Session constraints (exclude_allergens, budget_cap) only tighten.
    """
    if mode not in {"add", "set"}:
        raise TwiggyError(
            ErrorCode.INVALID_INPUT,
            f"Invalid mode '{mode}'.",
            "Use 'add' or 'set'.",
            status_code=422,
        )
    if quantity < 0 or (mode == "add" and quantity < 1) or quantity > MAX_ITEM_QUANTITY:
        raise TwiggyError(
            ErrorCode.INVALID_INPUT,
            f"Quantity must be between {'0' if mode == 'set' else '1'} and {MAX_ITEM_QUANTITY}.",
            "Specify a valid item quantity.",
            status_code=422,
        )

    dish = db.get(Dish, dish_id.strip())
    if dish is None:
        raise TwiggyError(
            ErrorCode.NOT_FOUND,
            f"Dish '{dish_id}' was not found.",
            "Search restaurants or get a menu to find a valid dish_id.",
            status_code=404,
        )
    restaurant = db.get(Restaurant, dish.restaurant_id)
    if restaurant is None:
        raise TwiggyError(
            ErrorCode.NOT_FOUND,
            f"Restaurant for dish '{dish_id}' was not found.",
            "Choose another dish.",
            status_code=404,
        )

    settings = get_settings()
    cart = get_or_create_cart(db, profile.user_id)

    # Tighten-only session constraints
    new_session_allergens = validate_allergens(exclude_allergens)
    effective_session_allergens = sorted(
        set(cart.excluded_allergens or []) | set(new_session_allergens)
    )
    effective_allergens = merge_allergens(profile.allergens or [], effective_session_allergens)
    effective_budget_cap = cart.budget_cap
    if budget_cap is not None:
        if budget_cap <= 0:
            raise TwiggyError(
                ErrorCode.INVALID_INPUT,
                "budget_cap must be a positive integer.",
                "Provide a positive rupee amount.",
                status_code=422,
            )
        effective_budget_cap = (
            min(effective_budget_cap, budget_cap)
            if effective_budget_cap is not None
            else budget_cap
        )

    # If removing via mode="set", quantity=0
    if mode == "set" and quantity == 0:
        existing_item = db.scalar(
            select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
        )
        if existing_item is not None:
            db.delete(existing_item)
            db.flush()
            remaining = _load_cart_items_with_dishes(db, cart.id)
            if not remaining:
                cart.restaurant_id = None
                cart.budget_cap = None
            cart.version += 1
        cart.excluded_allergens = effective_session_allergens
        if cart.restaurant_id is not None:
            cart.budget_cap = effective_budget_cap
        db.commit()
        return build_cart_response(db, profile, cart)

    # Enforce delivery area, restaurant open & dish safety BEFORE mutating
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
    check_restaurant_open_or_raise(
        restaurant_name=restaurant.name,
        is_open=restaurant.is_open,
        open_hours=restaurant.open_hours,
        enforce_open_hours=settings.enforce_open_hours,
        now_dt=datetime.now(UTC),
    )
    check_dish_allowed_or_raise(
        dish_name=dish.name,
        diet=profile.diet,
        forbidden_allergens=effective_allergens,
        dish_veg_type=dish.veg_type,
        jain_friendly=dish.jain_friendly,
        dish_allergens=dish.allergens or [],
    )

    # One restaurant per cart (validate BEFORE mutating or deleting anything)
    existing_pairs = _load_cart_items_with_dishes(db, cart.id)
    replacing_restaurant = bool(
        existing_pairs and cart.restaurant_id and cart.restaurant_id != restaurant.id
    )
    if replacing_restaurant and not replace_cart:
        existing_rest = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
        existing_name = existing_rest.name if existing_rest else "another restaurant"
        existing_dish_name = existing_pairs[0][1].name if existing_pairs else "items"
        msg = (
            f"Your cart has {existing_dish_name} from {existing_name}. "
            f"Want to switch to {dish.name} from {restaurant.name}? "
            "Say 'replace cart' to switch, or add it after you place this order."
        )
        raise TwiggyError(
            ErrorCode.DIFFERENT_RESTAURANT,
            msg,
            msg,
            status_code=409,
        )

    # Compute projected total and check hard budget_cap BEFORE deleting old items or committing
    effective_pairs = [] if replacing_restaurant else existing_pairs
    existing_map = {item.dish_id: (item, d) for item, d in effective_pairs}
    if dish.id in existing_map:
        cur_item, _ = existing_map[dish.id]
        new_qty = cur_item.quantity + quantity if mode == "add" else quantity
    else:
        cur_item = None
        new_qty = quantity

    if new_qty > MAX_ITEM_QUANTITY:
        raise TwiggyError(
            ErrorCode.INVALID_INPUT,
            f"Quantity cannot exceed {MAX_ITEM_QUANTITY}.",
            "Reduce the item quantity.",
            status_code=422,
        )

    projected_total = dish.price * new_qty + sum(
        d.price * it.quantity for did, (it, d) in existing_map.items() if did != dish.id
    )
    check_budget_cap_or_raise(projected_total, effective_budget_cap)

    # All policy checks passed — now safe to clear old items when replacing cart.
    if replacing_restaurant:
        for item, _ in existing_pairs:
            db.delete(item)
        db.flush()

    # Apply mutation
    cart.restaurant_id = restaurant.id
    cart.excluded_allergens = effective_session_allergens
    cart.budget_cap = effective_budget_cap
    if cur_item is not None:
        cur_item.quantity = new_qty
    else:
        db.add(
            CartItem(
                id=str(uuid.uuid4()),
                cart_id=cart.id,
                dish_id=dish.id,
                quantity=new_qty,
            )
        )
    cart.version += 1
    db.commit()
    return build_cart_response(db, profile, cart)
