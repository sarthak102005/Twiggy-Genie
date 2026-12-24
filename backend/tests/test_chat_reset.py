"""Tests for POST /api/chat/reset session visibility, constraint clearing, and safety."""

import os
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Base, ChatMessage, Dish, Order, Profile, Restaurant
from app.db.session import get_engine, get_session_factory
from app.main import app
from app.services import auth_service, cart_service, order_service
from scripts.seed import seed_database


@pytest.fixture(scope="module")
def reset_client(tmp_path_factory: pytest.TempPathFactory):
    db_path: Path = tmp_path_factory.mktemp("chatreset") / "chatreset.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()

    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        seed_database(db)

    yield TestClient(app)

    engine.dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def test_chat_reset_clears_session_constraints_preserves_profile_and_orders(
    reset_client: TestClient,
) -> None:
    with get_session_factory()() as db:
        user, tok = auth_service.create_eval_user_and_token(
            db, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500
        )
        profile = db.get(Profile, user.id)
        assert profile is not None

        rest = db.scalar(
            select(Restaurant).where(Restaurant.city == "Bengaluru", Restaurant.is_open.is_(True))
        )
        assert rest is not None
        dish = db.scalar(
            select(Dish).where(
                Dish.restaurant_id == rest.id,
                Dish.veg_type == "veg",
            )
        )
        assert dish is not None
        # Ensure dish doesn't contain peanut
        if "peanut" in (dish.allergens or []):
            dish = next(
                d
                for d in db.scalars(
                    select(Dish).where(Dish.restaurant_id == rest.id, Dish.veg_type == "veg")
                ).all()
                if "peanut" not in (d.allergens or [])
            )

        # Place an existing order that MUST stay untouched after reset
        cart_service.add_to_cart(db, profile, dish_id=dish.id, quantity=1)
        prev_ord = order_service.preview_order(db, profile)
        placed = order_service.place_order(db, profile, confirmation_id=prev_ord["confirmation_id"])
        order_id = placed["order_id"]

        # Add item to cart WITH session constraints (no soy, under ₹500)
        cart_service.add_to_cart(
            db,
            profile,
            dish_id=dish.id,
            quantity=1,
            exclude_allergens=["soy"],
            budget_cap=500,
        )

    headers = {"Authorization": f"Bearer {tok}"}

    # Seed chat history with persisted constraints, last_options, and pending preview
    hist = reset_client.get("/api/chat/history", headers=headers).json()
    old_session_id = hist["session_id"]
    with get_session_factory()() as db:
        db.add(
            ChatMessage(
                id=str(uuid.uuid4()),
                session_id=old_session_id,
                user_id=user.id,
                role="assistant",
                content="Preview ready.",
                constraints_json={
                    "pending_preview": {"confirmation_id": "abc123", "total": dish.price},
                    "shown_confirmation_id": "abc123",
                    "last_options": [{"dish_id": dish.id, "name": dish.name}],
                    "session_allergens": ["soy"],
                    "budget_cap": 300,
                },
            )
        )
        db.commit()

    # Cross-origin browser POST must be rejected with 403
    bad_origin = reset_client.post(
        "/api/chat/reset",
        json={"clear_cart": False},
        headers={**headers, "Origin": "https://evil.example.com"},
    )
    assert bad_origin.status_code == 403

    # 1. Reset WITHOUT clear_cart: clears session constraints, keeps cart items
    r1 = reset_client.post("/api/chat/reset", json={"clear_cart": False}, headers=headers)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["session_id"] != old_session_id
    assert d1["session_allergens"] == []
    assert d1["budget_cap"] is None
    assert len(d1["cart"]["items"]) == 1  # cart KEPT
    assert d1["cart"]["budget_cap"] is None
    assert d1["cart"]["excluded_allergens"] == []

    # Fresh history has no old cap/allergens/messages
    h_after = reset_client.get("/api/chat/history", headers=headers).json()
    assert h_after["session_id"] == d1["session_id"]
    assert h_after["messages"] == []
    assert h_after["session_allergens"] == []
    assert h_after["budget_cap"] is None

    # Profile allergens & diet MUST remain unchanged
    prof_after = reset_client.get("/api/me/profile", headers=headers).json()
    assert prof_after["diet"] == "veg"
    assert prof_after["allergens"] == ["peanut"]

    # 2. Reset WITH clear_cart=True: empties cart too, leaves placed order intact
    r2 = reset_client.post("/api/chat/reset", json={"clear_cart": True}, headers=headers)
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["cart"]["items"] == []
    assert d2["cart"]["total"] == 0

    # Placed order still exists unchanged
    with get_session_factory()() as db:
        kept_order = db.get(Order, order_id)
        assert kept_order is not None
        assert kept_order.total == dish.price
