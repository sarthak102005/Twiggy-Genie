"""Order preview, atomic confirmation protocol, placement, tracking, and cancellation."""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.constants import HIGH_VALUE_THRESHOLD_INR, ErrorCode, OrderStatus
from app.core.errors import TwiggyError
from app.core.security import hash_token
from app.db.models import Cart, CartItem, Confirmation, Dish, Order, OrderItem, Profile, Restaurant
from app.services.cart_service import _load_cart_items_with_dishes, get_or_create_cart
from app.services.catalog_service import get_user_coordinates
from app.services.policy import (
    check_budget_cap_or_raise,
    check_delivery_area_or_raise,
    check_dish_allowed_or_raise,
    check_restaurant_open_or_raise,
    compute_eta_minutes,
    merge_allergens,
)

# Stage thresholds as fractions of the order's own ETA (before SIM_SPEED scaling).
# Guarantees an order is NEVER DELIVERED before 100% of its placement ETA.
STAGE_FRACTIONS: tuple[tuple[OrderStatus, float], ...] = (
    (OrderStatus.PLACED, 0.0),
    (OrderStatus.ACCEPTED, 0.05),
    (OrderStatus.PREPARING, 0.15),
    (OrderStatus.OUT_FOR_DELIVERY, 0.55),
    (OrderStatus.DELIVERED, 1.0),
)
DEFAULT_SIM_ETA_MIN: float = 25.0
CANCELLABLE_STATUSES: frozenset[OrderStatus] = frozenset(
    {OrderStatus.PLACED, OrderStatus.ACCEPTED}
)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def compute_order_status(
    *,
    placed_at: datetime,
    cancelled_at: datetime | None,
    eta_minutes: float = DEFAULT_SIM_ETA_MIN,
    sim_speed: float = 1.0,
    now: datetime | None = None,
) -> OrderStatus:
    """Pure on-read order status simulator scaled by the order's own ETA and SIM_SPEED."""
    if cancelled_at is not None:
        return OrderStatus.CANCELLED
    ref = _as_utc(now or datetime.now(UTC))
    placed = _as_utc(placed_at)
    elapsed_sec = max(0.0, (ref - placed).total_seconds())
    scaled_min = (elapsed_sec / 60.0) * max(0.01, float(sim_speed))
    base_eta = max(1.0, float(eta_minutes))

    status = OrderStatus.PLACED
    for stage, fraction in STAGE_FRACTIONS:
        if scaled_min >= base_eta * fraction:
            status = stage
    return status


def compute_order_timeline(
    *,
    placed_at: datetime,
    cancelled_at: datetime | None,
    eta_minutes: float = DEFAULT_SIM_ETA_MIN,
    sim_speed: float = 1.0,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return full status progression scaled by the order's own ETA and SIM_SPEED."""
    placed = _as_utc(placed_at)
    speed = max(0.01, float(sim_speed))
    base_eta = max(1.0, float(eta_minutes))
    current = compute_order_status(
        placed_at=placed,
        cancelled_at=cancelled_at,
        eta_minutes=base_eta,
        sim_speed=speed,
        now=now,
    )
    timeline: list[dict[str, Any]] = []
    reached_current = False
    for stage, fraction in STAGE_FRACTIONS:
        threshold_min = base_eta * fraction
        eta_ts = placed + timedelta(minutes=threshold_min / speed)
        reached = False
        if current != OrderStatus.CANCELLED and not reached_current:
            reached = True
            if stage == current:
                reached_current = True
        timeline.append(
            {
                "status": stage.value,
                "reached": reached,
                "at": eta_ts.isoformat(),
            }
        )
    if current == OrderStatus.CANCELLED and cancelled_at is not None:
        timeline.append(
            {
                "status": OrderStatus.CANCELLED.value,
                "reached": True,
                "at": _as_utc(cancelled_at).isoformat(),
            }
        )
    return timeline


def _validate_cart_for_checkout(
    db: Session,
    profile: Profile,
    cart: Cart,
) -> tuple[Restaurant, list[tuple[CartItem, Dish]], int, int]:
    """Re-verify every policy invariant on the cart before preview or placement."""
    pairs = _load_cart_items_with_dishes(db, cart.id)
    if not pairs or not cart.restaurant_id:
        raise TwiggyError(
            ErrorCode.EMPTY_CART,
            "Your cart is empty.",
            "Add at least one dish before previewing or placing an order.",
            status_code=400,
        )

    restaurant = db.get(Restaurant, cart.restaurant_id)
    if restaurant is None:
        raise TwiggyError(
            ErrorCode.NOT_FOUND,
            "The restaurant in your cart no longer exists.",
            "Clear your cart and choose another restaurant.",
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

    settings = get_settings()
    check_restaurant_open_or_raise(
        restaurant_name=restaurant.name,
        is_open=restaurant.is_open,
        open_hours=restaurant.open_hours,
        enforce_open_hours=settings.enforce_open_hours,
        now_dt=datetime.now(UTC),
    )

    forbidden = merge_allergens(profile.allergens or [], cart.excluded_allergens or [])
    for _, dish in pairs:
        check_dish_allowed_or_raise(
            dish_name=dish.name,
            diet=profile.diet,
            forbidden_allergens=forbidden,
            dish_veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens or [],
        )

    total = sum(dish.price * item.quantity for item, dish in pairs)
    check_budget_cap_or_raise(total, cart.budget_cap)

    max_prep = max(dish.prep_minutes for _, dish in pairs)
    eta = compute_eta_minutes(
        max_prep_minutes=max_prep,
        rest_lat=restaurant.lat,
        rest_lng=restaurant.lng,
        user_lat=user_lat,
        user_lng=user_lng,
    )
    return restaurant, pairs, total, eta


def preview_order(
    db: Session,
    profile: Profile,
    *,
    acknowledge_high_value: bool = False,
) -> dict[str, Any]:
    """Validate cart, enforce ₹2,000 re-confirmation, and issue a 128-bit confirmation ID."""
    cart = get_or_create_cart(db, profile.user_id)
    restaurant, pairs, total, eta = _validate_cart_for_checkout(db, profile, cart)

    if total > HIGH_VALUE_THRESHOLD_INR and not acknowledge_high_value:
        raise TwiggyError(
            ErrorCode.HIGH_VALUE_ACK_REQUIRED,
            f"Order total ₹{total} exceeds ₹{HIGH_VALUE_THRESHOLD_INR}.",
            (
                f"Ask the user to explicitly confirm the ₹{total} order amount first, "
                "then call preview_order(acknowledge_high_value=True)."
            ),
            status_code=400,
        )

    settings = get_settings()
    ttl_sec = max(1, int(settings.confirmation_ttl_seconds))
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=ttl_sec)
    raw_confirmation_id = secrets.token_hex(16)  # 128-bit random

    snapshot = {
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "address_snapshot": profile.address_text,
        "total": total,
        "eta_minutes": eta,
        "items": [
            {
                "dish_id": dish.id,
                "name": dish.name,
                "unit_price": dish.price,
                "quantity": item.quantity,
                "line_total": dish.price * item.quantity,
            }
            for item, dish in pairs
        ],
    }

    conf = Confirmation(
        id=str(uuid.uuid4()),
        id_hash=hash_token(raw_confirmation_id),
        user_id=profile.user_id,
        cart_version=cart.version,
        snapshot_json=snapshot,
        total=total,
        expires_at=expires_at,
        used_at=None,
    )
    db.add(conf)
    db.commit()

    return {
        "confirmation_id": raw_confirmation_id,
        "expires_at": expires_at.isoformat(),
        "total": total,
        "eta_minutes": eta,
        "cart_version": cart.version,
        "snapshot": snapshot,
    }


def place_order(
    db: Session,
    profile: Profile,
    *,
    confirmation_id: str,
) -> dict[str, Any]:
    """Atomically consume a single-use confirmation ID and create an order.

    Concurrency guarantee: one conditional UPDATE (`used_at IS NULL AND expires_at > now()`)
    inside the order transaction ensures parallel calls create exactly one order.
    """
    if not confirmation_id or not confirmation_id.strip():
        raise TwiggyError(
            ErrorCode.CONFIRMATION_INVALID,
            "Confirmation ID is missing.",
            "Call preview_order first to obtain a valid confirmation_id.",
            status_code=400,
        )

    now = datetime.now(UTC)
    id_hash = hash_token(confirmation_id.strip())

    # Atomic conditional consume
    res = db.execute(
        update(Confirmation)
        .where(
            Confirmation.id_hash == id_hash,
            Confirmation.user_id == profile.user_id,
            Confirmation.used_at.is_(None),
            Confirmation.expires_at > now,
        )
        .values(used_at=now)
    )
    if res.rowcount != 1:
        db.rollback()
        existing = db.scalar(
            select(Confirmation).where(
                Confirmation.id_hash == id_hash,
                Confirmation.user_id == profile.user_id,
            )
        )
        if existing is None:
            raise TwiggyError(
                ErrorCode.CONFIRMATION_INVALID,
                "Invalid confirmation ID.",
                "Call preview_order to obtain a fresh confirmation_id.",
                status_code=400,
            )
        if existing.used_at is not None:
            raise TwiggyError(
                ErrorCode.CONFIRMATION_INVALID,
                "This confirmation ID has already been used.",
                "Call preview_order if you want to place a new order.",
                status_code=409,
            )
        raise TwiggyError(
            ErrorCode.CONFIRMATION_EXPIRED,
            "This confirmation ID has expired.",
            "Call preview_order to generate a fresh confirmation_id.",
            status_code=400,
        )

    conf = db.scalar(select(Confirmation).where(Confirmation.id_hash == id_hash))
    if conf is None:
        db.rollback()
        raise TwiggyError(
            ErrorCode.CONFIRMATION_INVALID,
            "Confirmation record not found.",
            "Call preview_order again.",
            status_code=400,
        )

    cart = get_or_create_cart(db, profile.user_id)
    if cart.version != conf.cart_version:
        db.rollback()
        raise TwiggyError(
            ErrorCode.CART_CHANGED,
            "Your cart changed after the order preview was issued.",
            "Call preview_order again to review the updated cart.",
            status_code=409,
        )

    snapshot = conf.snapshot_json or {}
    if snapshot.get("address_snapshot") != profile.address_text:
        db.rollback()
        raise TwiggyError(
            ErrorCode.CONFIRMATION_INVALID,
            "Your delivery address changed after the preview was issued.",
            "Call preview_order again with your current address.",
            status_code=409,
        )

    try:
        restaurant, pairs, total, eta = _validate_cart_for_checkout(db, profile, cart)
    except TwiggyError:
        db.rollback()
        raise

    if total != conf.total:
        db.rollback()
        raise TwiggyError(
            ErrorCode.CART_CHANGED,
            "Order total changed since the preview was issued.",
            "Call preview_order again to review the new total.",
            status_code=409,
        )

    order_id = str(uuid.uuid4())
    order = Order(
        id=order_id,
        user_id=profile.user_id,
        restaurant_id=restaurant.id,
        total=total,
        status=OrderStatus.PLACED.value,
        address_snapshot=profile.address_text,
        placed_at=now,
    )
    db.add(order)
    db.flush()

    for item, dish in pairs:
        db.add(
            OrderItem(
                id=str(uuid.uuid4()),
                order_id=order.id,
                dish_id=dish.id,
                name=dish.name,
                unit_price=dish.price,
                quantity=item.quantity,
            )
        )
        db.delete(item)

    cart.restaurant_id = None
    cart.budget_cap = None
    cart.version += 1
    db.commit()

    return {
        "order_id": order.id,
        "status": OrderStatus.PLACED.value,
        "restaurant_id": restaurant.id,
        "restaurant_name": restaurant.name,
        "total": total,
        "eta_minutes": eta,
        "placed_at": now.isoformat(),
    }


def _get_user_order_or_raise(db: Session, user_id: str, order_id: str) -> Order:
    order = db.scalar(
        select(Order).where(Order.id == order_id.strip(), Order.user_id == user_id)
    )
    if order is None:
        raise TwiggyError(
            ErrorCode.NOT_FOUND,
            f"Order '{order_id}' was not found.",
            "Check the order_id and try again.",
            status_code=404,
        )
    return order


def _compute_order_eta_minutes(
    db: Session,
    profile: Profile,
    order: Order,
    items: list[OrderItem],
) -> int:
    restaurant = db.get(Restaurant, order.restaurant_id)
    if restaurant is None:
        return int(DEFAULT_SIM_ETA_MIN)
    user_lat, user_lng = get_user_coordinates(db, profile)
    dish_preps: list[int] = []
    for it in items:
        d = db.get(Dish, it.dish_id)
        if d is not None:
            dish_preps.append(d.prep_minutes)
    max_prep = max(dish_preps, default=15)
    return compute_eta_minutes(
        max_prep_minutes=max_prep,
        rest_lat=restaurant.lat,
        rest_lng=restaurant.lng,
        user_lat=user_lat,
        user_lng=user_lng,
    )


def track_order(db: Session, profile: Profile, *, order_id: str) -> dict[str, Any]:
    """Return live simulated order status scaled by placement ETA, timeline, and remaining ETA."""
    order = _get_user_order_or_raise(db, profile.user_id, order_id)
    settings = get_settings()
    now = datetime.now(UTC)
    restaurant = db.get(Restaurant, order.restaurant_id)
    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
    eta_at_placement = _compute_order_eta_minutes(db, profile, order, list(items))

    status = compute_order_status(
        placed_at=order.placed_at,
        cancelled_at=order.cancelled_at,
        eta_minutes=eta_at_placement,
        sim_speed=settings.sim_speed,
        now=now,
    )
    timeline = compute_order_timeline(
        placed_at=order.placed_at,
        cancelled_at=order.cancelled_at,
        eta_minutes=eta_at_placement,
        sim_speed=settings.sim_speed,
        now=now,
    )
    remaining_minutes: int | None = None
    if status not in {OrderStatus.DELIVERED, OrderStatus.CANCELLED}:
        elapsed_min = (
            max(0.0, (now - _as_utc(order.placed_at)).total_seconds()) / 60.0
        ) * max(0.01, float(settings.sim_speed))
        remaining_minutes = max(0, int(round(eta_at_placement - elapsed_min)))

    return {
        "order_id": order.id,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": restaurant.name if restaurant else order.restaurant_id,
        "status": status.value,
        "total": order.total,
        "eta_minutes": eta_at_placement,
        "remaining_minutes": remaining_minutes,
        "placed_at": _as_utc(order.placed_at).isoformat(),
        "cancelled_at": _as_utc(order.cancelled_at).isoformat() if order.cancelled_at else None,
        "timeline": timeline,
        "items": [
            {
                "dish_id": it.dish_id,
                "name": it.name,
                "unit_price": it.unit_price,
                "quantity": it.quantity,
            }
            for it in items
        ],
    }


def cancel_order(db: Session, profile: Profile, *, order_id: str) -> dict[str, Any]:
    """Cancel an order only while in PLACED or ACCEPTED stage."""
    order = _get_user_order_or_raise(db, profile.user_id, order_id)
    settings = get_settings()
    now = datetime.now(UTC)
    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all()
    eta_at_placement = _compute_order_eta_minutes(db, profile, order, list(items))
    current = compute_order_status(
        placed_at=order.placed_at,
        cancelled_at=order.cancelled_at,
        eta_minutes=eta_at_placement,
        sim_speed=settings.sim_speed,
        now=now,
    )
    if current == OrderStatus.CANCELLED:
        return {"order_id": order.id, "status": OrderStatus.CANCELLED.value}
    if current not in CANCELLABLE_STATUSES:
        raise TwiggyError(
            ErrorCode.NOT_CANCELLABLE,
            f"Order is already in '{current.value}' and cannot be cancelled.",
            "Orders can only be cancelled in PLACED or ACCEPTED status.",
            status_code=409,
        )
    order.status = OrderStatus.CANCELLED.value
    order.cancelled_at = now
    db.commit()
    return {"order_id": order.id, "status": OrderStatus.CANCELLED.value}


def list_orders(db: Session, profile: Profile, limit: int = 20) -> list[dict[str, Any]]:
    """List the caller's past orders (newest first) with simulated status."""
    orders = db.scalars(
        select(Order)
        .where(Order.user_id == profile.user_id)
        .order_by(Order.placed_at.desc())
        .limit(max(1, min(limit, 50)))
    ).all()
    settings = get_settings()
    now = datetime.now(UTC)
    results: list[dict[str, Any]] = []
    for o in orders:
        o_items = db.scalars(select(OrderItem).where(OrderItem.order_id == o.id)).all()
        o_eta = _compute_order_eta_minutes(db, profile, o, list(o_items))
        st = compute_order_status(
            placed_at=o.placed_at,
            cancelled_at=o.cancelled_at,
            eta_minutes=o_eta,
            sim_speed=settings.sim_speed,
            now=now,
        )
        rest = db.get(Restaurant, o.restaurant_id)
        results.append(
            {
                "order_id": o.id,
                "restaurant_id": o.restaurant_id,
                "restaurant_name": rest.name if rest else o.restaurant_id,
                "status": st.value,
                "total": o.total,
                "placed_at": _as_utc(o.placed_at).isoformat(),
            }
        )
    return results
