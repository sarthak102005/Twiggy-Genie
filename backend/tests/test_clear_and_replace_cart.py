"""Tests for broadened clear-cart, deterministic replace-and-add, and cross-restaurant wording."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.agent.graph import build_genie_graph
from app.agent.options import extract_replace_and_add, is_cancel_command
from app.core.constants import ErrorCode
from app.core.errors import TwiggyError
from app.db.models import Base, Dish, Profile, Restaurant, User
from app.services import cart_service, order_service


def _make_db(
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
) -> tuple[Session, Profile]:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, future=True)()

    user = User(id="u1", email="u1@test.local", password_hash="x", is_eval=True)
    profile = Profile(
        user_id="u1",
        diet=diet,
        allergens=list(allergens or []),
        city=city,
        address_text="12 MG Road, Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    r_old = Restaurant(
        id="R001",
        name="Dosa Junction 1",
        city="Bengaluru",
        cuisine="South Indian",
        rating=4.3,
        price_band="budget",
        open_hours="09:00-23:00",
        is_open=True,
        lat=12.972,
        lng=77.595,
        description_raw="",
    )
    r_new = Restaurant(
        id="R049",
        name="Chaat House 49",
        city="Bengaluru",
        cuisine="North Indian",
        rating=4.4,
        price_band="mid",
        open_hours="09:00-23:00",
        is_open=True,
        lat=12.973,
        lng=77.596,
        description_raw="",
    )
    d_old = Dish(
        id="D0001",
        restaurant_id="R001",
        name="Mysore Masala Dosa",
        veg_type="veg",
        jain_friendly=False,
        spice_level=2,
        allergens=[],
        price=150,
        prep_minutes=15,
        rating=4.4,
    )
    d_new = Dish(
        id="D1206",
        restaurant_id="R049",
        name="Paneer Butter Masala",
        veg_type="veg",
        jain_friendly=False,
        spice_level=2,
        allergens=["dairy"],
        price=260,
        prep_minutes=20,
        rating=4.5,
    )
    session.add_all([user, profile, r_old, r_new, d_old, d_new])
    session.commit()
    return session, profile


class _ServiceBackedMcp:
    """Thin MCP adapter calling real cart_service and order_service."""

    def __init__(self, db: Session, profile: Profile) -> None:
        self.db = db
        self.profile = profile

    async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
        return []

    async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        try:
            if name == "add_to_cart":
                res = cart_service.add_to_cart(self.db, self.profile, **args)
                return False, res
            if name == "preview_order":
                res = order_service.preview_order(self.db, self.profile, **args)
                return False, res
            return False, {}
        except TwiggyError as exc:
            return True, exc.to_payload()


class _NoLLM:
    async def complete(self, **kwargs: Any) -> Any:
        raise AssertionError("No LLM call allowed on deterministic clear/replace path")


def test_clear_command_variants() -> None:
    for msg in (
        "cancel",
        "clear cart",
        "clear my cart",
        "empty the cart",
        "empty my cart",
        "remove everything",
        "start over",
        "cart khali karo",
        "cart hatao",
        "cart saaf karo",
    ):
        assert is_cancel_command(msg), f"Expected cancel match for {msg!r}"

    assert not is_cancel_command("add paneer butter masala from chaat house 49")
    assert extract_replace_and_add("add paneer butter masala from chaat house 49") is None


@pytest.mark.parametrize(
    "msg",
    [
        "clear cart and add paneer butter masala from chaat house 49",
        "replace cart with paneer butter masala from chaat house 49",
    ],
)
def test_replace_cart_and_add_switches_restaurant_and_invalidates_old_confirmation(
    msg: str,
) -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1)
    old_preview = order_service.preview_order(db, profile)
    old_cid = old_preview["confirmation_id"]
    cur_cart = cart_service.view_cart(db, profile)

    emitted: list[tuple[str, dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        emitted.append((ev, data))

    graph = build_genie_graph(
        mcp_client=_ServiceBackedMcp(db, profile),  # type: ignore[arg-type]
        llm_router=_NoLLM(),  # type: ignore[arg-type]
        emit=emit,
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": msg,
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": cur_cart,
                "pending_preview": old_preview,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    new_cart = cart_service.view_cart(db, profile)
    assert new_cart["restaurant_id"] == "R049"
    assert new_cart["restaurant_name"] == "Chaat House 49"
    assert len(new_cart["items"]) == 1
    assert new_cart["items"][0]["dish_id"] == "D1206"
    assert new_cart["items"][0]["name"] == "Paneer Butter Masala"
    assert new_cart["version"] > cur_cart["version"]
    assert "Paneer Butter Masala" in str(out.get("final_reply") or "")
    assert "Chaat House 49" in str(out.get("final_reply") or "")

    # Stale confirmation id from before replace MUST be rejected.
    with pytest.raises(TwiggyError) as exc_info:
        order_service.place_order(db, profile, confirmation_id=old_cid)
    assert exc_info.value.code in {ErrorCode.CONFIRMATION_INVALID, ErrorCode.CART_CHANGED}


@pytest.mark.parametrize("msg", ["empty my cart", "cart khali karo"])
def test_bare_clear_cart_empties_drops_caps_and_replies_cart_cleared(msg: str) -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1)
    old_preview = order_service.preview_order(db, profile)
    cur_cart = cart_service.view_cart(db, profile)

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(
        mcp_client=_ServiceBackedMcp(db, profile),  # type: ignore[arg-type]
        llm_router=_NoLLM(),  # type: ignore[arg-type]
        emit=emit,
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": msg,
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": 300,
                "max_eta_min": 30,
                "cart": cur_cart,
                "pending_preview": old_preview,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    after = cart_service.view_cart(db, profile)
    assert after["items"] == []
    assert after["version"] > cur_cart["version"]
    assert out.get("pending_preview") is None
    assert out.get("budget_cap") is None
    assert out.get("max_eta_min") is None
    assert out.get("final_reply") == "Cart cleared."


def test_plain_cross_restaurant_add_still_refused_with_customer_wording() -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1)
    with pytest.raises(TwiggyError) as exc_info:
        cart_service.add_to_cart(db, profile, dish_id="D1206", quantity=1, replace_cart=False)
    err = exc_info.value
    assert err.code == ErrorCode.DIFFERENT_RESTAURANT
    assert "Dosa Junction 1" in err.message
    assert "Mysore Masala Dosa from Dosa Junction 1" in err.message
    assert "Paneer Butter Masala from Chaat House 49" in err.message
    assert "replace cart" in err.message.lower()
    assert "replace_cart" not in err.message
    assert "DIFFERENT_RESTAURANT" not in err.message


def test_replace_into_allergen_blocked_dish_keeps_original_cart() -> None:
    db, profile = _make_db(allergens=["dairy"])
    cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1)
    before = cart_service.view_cart(db, profile)

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(
        mcp_client=_ServiceBackedMcp(db, profile),  # type: ignore[arg-type]
        llm_router=_NoLLM(),  # type: ignore[arg-type]
        emit=emit,
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "replace cart with paneer butter masala from chaat house 49",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": ["dairy"],
                "session_allergens": [],
                "cart": before,
                "pending_preview": None,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    after = cart_service.view_cart(db, profile)
    assert after["restaurant_id"] == "R001"
    assert len(after["items"]) == 1
    assert after["items"][0]["dish_id"] == "D0001"
    assert "contains dairy, which is on your profile" in str(out.get("final_reply") or "").lower()
    assert "unchanged" in str(out.get("final_reply") or "").lower()


def test_replace_over_budget_cap_keeps_original_cart() -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1, budget_cap=200)
    with pytest.raises(TwiggyError) as exc_info:
        cart_service.add_to_cart(db, profile, dish_id="D1206", quantity=1, replace_cart=True)
    assert exc_info.value.code == ErrorCode.OVER_BUDGET_CAP
    after = cart_service.view_cart(db, profile)
    assert after["restaurant_id"] == "R001"
    assert len(after["items"]) == 1
    assert after["items"][0]["dish_id"] == "D0001"
