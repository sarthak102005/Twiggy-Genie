"""Tests for cross-city delivery rejection and max delivery distance sanity limit."""

import os
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.constants import ErrorCode
from app.core.errors import TwiggyError, customer_message_for_code
from app.db.models import CartItem, Dish, Profile, Restaurant
from app.db.session import get_engine, get_session_factory
from app.services import auth_service, cart_service, catalog_service, order_service
from app.services.policy import check_delivery_area_or_raise, normalize_city
from scripts.seed import seed_database


@pytest.fixture(scope="module")
def area_db(tmp_path_factory: pytest.TempPathFactory):
    db_path: Path = tmp_path_factory.mktemp("area") / "area.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()

    engine = get_engine()
    from app.db.models import Base

    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        seed_database(db)

    yield get_session_factory()

    engine.dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def test_policy_rejects_cross_city_and_excess_distance() -> None:
    with pytest.raises(TwiggyError) as exc_city:
        check_delivery_area_or_raise(
            restaurant_name="Sweet Co 111",
            restaurant_city="Delhi",
            user_city="Bengaluru",
            rest_lat=28.6139,
            rest_lng=77.2090,
            user_lat=12.9716,
            user_lng=77.5946,
        )
    assert exc_city.value.code == ErrorCode.OUT_OF_DELIVERY_AREA

    # Same city name, but coordinates > 50 km apart
    with pytest.raises(TwiggyError) as exc_dist:
        check_delivery_area_or_raise(
            restaurant_name="Far Away Diner",
            restaurant_city="Bengaluru",
            user_city="Bengaluru",
            rest_lat=12.9716,
            rest_lng=77.5946,
            user_lat=13.7000,
            user_lng=77.5946,
        )
    assert exc_dist.value.code == ErrorCode.OUT_OF_DELIVERY_AREA
    assert "outside your delivery area" in customer_message_for_code(
        ErrorCode.OUT_OF_DELIVERY_AREA.value
    ).lower()


def test_get_menu_add_preview_place_reject_cross_city(area_db) -> None:
    with area_db() as db:
        user, _ = auth_service.create_eval_user_and_token(
            db, diet="nonveg", allergens=[], city="Bengaluru", budget=None
        )
        profile = db.get(Profile, user.id)
        assert profile is not None

        # R111 is in Delhi, open
        delhi_rest = db.get(Restaurant, "R111")
        assert delhi_rest is not None and delhi_rest.city == "Delhi" and delhi_rest.is_open
        delhi_dish = db.scalar(select(Dish).where(Dish.restaurant_id == "R111"))
        assert delhi_dish is not None

        # 1. get_menu blocked
        with pytest.raises(TwiggyError) as exc_menu:
            catalog_service.get_menu(db, profile, "R111")
        assert exc_menu.value.code == ErrorCode.OUT_OF_DELIVERY_AREA

        # 2. add_to_cart blocked
        with pytest.raises(TwiggyError) as exc_add:
            cart_service.add_to_cart(db, profile, dish_id=delhi_dish.id, quantity=1)
        assert exc_add.value.code == ErrorCode.OUT_OF_DELIVERY_AREA

        # 3. preview_order blocked even if a cart row somehow exists
        cart = cart_service.get_or_create_cart(db, profile.user_id)
        cart.restaurant_id = delhi_rest.id
        db.add(CartItem(id="ci-cross-1", cart_id=cart.id, dish_id=delhi_dish.id, quantity=1))
        cart.version += 1
        db.commit()

        with pytest.raises(TwiggyError) as exc_prev:
            order_service.preview_order(db, profile)
        assert exc_prev.value.code == ErrorCode.OUT_OF_DELIVERY_AREA

        # 4. place_order blocked if user switched city after preview was issued
        bng_rest = db.scalar(
            select(Restaurant).where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
        )
        assert bng_rest is not None
        bng_dish = db.scalar(select(Dish).where(Dish.restaurant_id == bng_rest.id))
        assert bng_dish is not None

        # Replace cart cleanly with a Bengaluru dish and issue a valid preview
        cart_service.add_to_cart(
            db, profile, dish_id=bng_dish.id, quantity=1, replace_cart=True
        )
        prev = order_service.preview_order(db, profile)

        # Simulate user changing city before calling place_order
        profile.city = "Mumbai"
        db.commit()

        with pytest.raises(TwiggyError) as exc_place:
            order_service.place_order(db, profile, confirmation_id=prev["confirmation_id"])
        assert exc_place.value.code == ErrorCode.OUT_OF_DELIVERY_AREA


def test_normalize_city_aliases_and_unknown_city(area_db) -> None:
    expected = {
        "  Bangalore  ": "Bengaluru",
        "blr": "Bengaluru",
        "BOMBAY": "Mumbai",
        "bom": "Mumbai",
        "New Delhi": "Delhi",
        "gurugram": "Delhi",
        "Gurgaon": "Delhi",
        "madras": "Chennai",
        "poona": "Pune",
        "Hyderabad": "Hyderabad",
        "hyd": "Hyderabad",
        "secunderabad": "Hyderabad",
    }
    for raw, canon in expected.items():
        assert normalize_city(raw) == canon

    with pytest.raises(TwiggyError) as exc:
        normalize_city("Kolkata")
    assert exc.value.code == ErrorCode.INVALID_INPUT
    for city in ("Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"):
        assert city in exc.value.message

    # End-to-end via service layer: alias in eval user & profile update + search
    with area_db() as db:
        user, _ = auth_service.create_eval_user_and_token(
            db, diet="veg", allergens=[], city="Bangalore", budget=None
        )
        profile = auth_service.get_profile(db, user.id)
        assert profile.city == "Bengaluru"

        results = catalog_service.search_restaurants(db, profile, limit=2)
        assert len(results) > 0
        assert all(r["city"] == "Bengaluru" for r in results)

        updated = auth_service.update_profile(db, user.id, city="Bombay")
        assert updated.city == "Mumbai"

        with pytest.raises(TwiggyError) as exc_upd:
            auth_service.update_profile(db, user.id, city="Atlantis")
        assert exc_upd.value.code == ErrorCode.INVALID_INPUT
        assert "Bengaluru" in exc_upd.value.message

        # Delivery-area check accepts alias matching canonical restaurant city
        check_delivery_area_or_raise(
            restaurant_name="Sweet Co 111",
            restaurant_city="Delhi",
            user_city="New Delhi",
            rest_lat=28.6139,
            rest_lng=77.2090,
            user_lat=28.6139,
            user_lng=77.2090,
        )

