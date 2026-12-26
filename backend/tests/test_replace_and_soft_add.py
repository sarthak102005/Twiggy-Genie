"""Regression tests for both live bugs: explicit replace priority and SOFT filter on named add."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.agent.graph import build_genie_graph
from app.agent.options import extract_replace_and_add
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
    db = sessionmaker(bind=engine, future=True)()
    db.add(User(id="u1", email="u1@test.local", password_hash="x", is_eval=True))
    profile = Profile(
        user_id="u1",
        diet=diet,
        allergens=list(allergens or []),
        city=city,
        address_text="12 CP, Delhi",
        lat=28.63,
        lng=77.22,
    )
    r_old = Restaurant(
        id="R073",
        name="Tadka Cafe 73",
        city=city,
        cuisine="North Indian",
        rating=4.4,
        price_band="mid",
        open_hours="09:00-23:00",
        is_open=True,
        lat=28.63,
        lng=77.22,
        description_raw="",
    )
    r_new = Restaurant(
        id="R061",
        name="Royal Darbar 61",
        city=city,
        cuisine="Street Food",
        rating=4.3,
        price_band="budget",
        open_hours="09:00-23:00",
        is_open=True,
        lat=28.631,
        lng=77.221,
        description_raw="",
    )
    d_old = Dish(
        id="D0731",
        restaurant_id="R073",
        name="Paneer Butter Masala",
        veg_type="veg",
        jain_friendly=False,
        spice_level=2,
        allergens=["dairy"],
        price=260,
        prep_minutes=18,
        rating=4.4,
    )
    d_new = Dish(
        id="D1504",
        restaurant_id="R061",
        name="Pav Bhaji",
        veg_type="veg",
        jain_friendly=False,
        spice_level=2,
        allergens=["gluten", "dairy"],
        price=150,
        prep_minutes=15,
        rating=4.3,
    )
    db.add_all([profile, r_old, r_new, d_old, d_new])
    db.commit()
    return db, profile


class _SvcMcp:
    def __init__(self, db: Session, profile: Profile) -> None:
        self.db = db
        self.profile = profile
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
        return []

    async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        self.calls.append((name, dict(args)))
        try:
            if name == "add_to_cart":
                return False, cart_service.add_to_cart(self.db, self.profile, **args)
            if name == "preview_order":
                return False, order_service.preview_order(self.db, self.profile, **args)
            return False, {}
        except TwiggyError as exc:
            return True, exc.to_payload()


class _NoLLM:
    async def complete(self, **kwargs: Any) -> Any:
        raise AssertionError("Should stay deterministic (0 LLM calls)")


def test_extract_replace_and_add_variants() -> None:
    assert extract_replace_and_add("replace my cart with pav bhaji from royal darbar 61") == (
        "pav bhaji",
        "royal darbar 61",
    )
    assert extract_replace_and_add("switch my cart to dosa") == ("dosa", None)
    assert extract_replace_and_add("change the cart to dosa from udupi") == ("dosa", "udupi")
    assert extract_replace_and_add("swap my cart for biryani") == ("biryani", None)
    assert extract_replace_and_add("add pav bhaji from royal darbar 61") is None


def test_bug1_explicit_replace_not_hijacked_by_pick_option() -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D0731", quantity=1)
    cur_cart = cart_service.view_cart(db, profile)
    mcp = _SvcMcp(db, profile)

    # Crucially, last_options ALREADY contains Pav Bhaji from Royal Darbar 61!
    last_opts = [
        {
            "dish_id": "D1504",
            "name": "Pav Bhaji",
            "restaurant_id": "R061",
            "restaurant_name": "Royal Darbar 61",
            "price": 150,
            "spice_level": 2,
            "eta_minutes": 18,
            "allergens": ["gluten", "dairy"],
        }
    ]

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "replace my cart with pav bhaji from royal darbar 61",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "locked_session_allergens": [],
                "soft_session_allergens": [],
                "session_allergens": [],
                "cart": cur_cart,
                "last_options": last_opts,
                "tool_trace": [],
            }
        )
    )
    assert any(n == "add_to_cart" and a.get("replace_cart") is True for n, a in mcp.calls)
    after = cart_service.view_cart(db, profile)
    assert after["restaurant_id"] == "R061"
    assert len(after["items"]) == 1
    assert after["items"][0]["name"] == "Pav Bhaji"
    assert "Replaced your cart with Pav Bhaji" in str(out.get("final_reply") or "")


def test_bug2_soft_gluten_filter_named_dish_adds_with_note() -> None:
    db, profile = _make_db()
    mcp = _SvcMcp(db, profile)
    last_opts = [
        {
            "dish_id": "D1504",
            "name": "Pav Bhaji",
            "restaurant_id": "R061",
            "restaurant_name": "Royal Darbar 61",
            "price": 150,
            "spice_level": 2,
            "eta_minutes": 18,
            "allergens": ["gluten", "dairy"],
        }
    ]

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "Pav Bhaji from Royal Darbar 61",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "locked_session_allergens": [],
                "soft_session_allergens": ["gluten"],
                "session_allergens": ["gluten"],
                "cart": {"items": [], "total": 0},
                "last_options": last_opts,
                "tool_trace": [],
            }
        )
    )
    # Soft gluten must NOT have been passed to add_to_cart
    add_call = next(a for n, a in mcp.calls if n == "add_to_cart")
    assert "gluten" not in (add_call.get("exclude_allergens") or [])
    after = cart_service.view_cart(db, profile)
    assert len(after["items"]) == 1
    assert after["items"][0]["dish_id"] == "D1504"
    reply = str(out.get("final_reply") or "")
    assert "contains gluten, which you filtered earlier" in reply
    assert "Added because you asked for it by name." in reply


def test_locked_and_profile_allergen_refused_with_named_source() -> None:
    # LOCKED allergen
    db1, p1 = _make_db()
    mcp1 = _SvcMcp(db1, p1)
    last_opts = [
        {
            "dish_id": "D1504",
            "name": "Pav Bhaji",
            "restaurant_id": "R061",
            "restaurant_name": "Royal Darbar 61",
            "price": 150,
            "spice_level": 2,
            "eta_minutes": 18,
            "allergens": ["gluten", "dairy"],
        }
    ]

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    g1 = build_genie_graph(mcp_client=mcp1, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out1 = asyncio.run(
        g1.ainvoke(
            {
                "user_text": "Pav Bhaji from Royal Darbar 61",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "locked_session_allergens": ["gluten"],
                "soft_session_allergens": [],
                "session_allergens": ["gluten"],
                "cart": {"items": [], "total": 0},
                "last_options": last_opts,
                "tool_trace": [],
            }
        )
    )
    r1 = str(out1.get("final_reply") or "")
    assert "Pav Bhaji contains gluten, which is on your allergy list." in r1
    assert "an allergen you avoid" not in r1
    assert cart_service.view_cart(db1, p1)["items"] == []

    # Profile allergen (replace refused keeps original cart!)
    db2, p2 = _make_db(allergens=["gluten"])
    cart_service.add_to_cart(db2, p2, dish_id="D0731", quantity=1)
    cur_cart = cart_service.view_cart(db2, p2)
    mcp2 = _SvcMcp(db2, p2)
    g2 = build_genie_graph(mcp_client=mcp2, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out2 = asyncio.run(
        g2.ainvoke(
            {
                "user_text": "replace my cart with pav bhaji from royal darbar 61",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": ["gluten"],
                "locked_session_allergens": [],
                "soft_session_allergens": [],
                "session_allergens": [],
                "cart": cur_cart,
                "last_options": last_opts,
                "tool_trace": [],
            }
        )
    )
    r2 = str(out2.get("final_reply") or "")
    assert "contains gluten, which is on your profile." in r2
    assert "unchanged" in r2.lower()
    after2 = cart_service.view_cart(db2, p2)
    assert after2["restaurant_id"] == "R073"
    assert after2["items"][0]["dish_id"] == "D0731"


def test_plain_add_still_refused_with_real_names() -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D0731", quantity=1)
    with pytest.raises(TwiggyError) as exc_info:
        cart_service.add_to_cart(db, profile, dish_id="D1504", quantity=1, replace_cart=False)
    assert exc_info.value.code == ErrorCode.DIFFERENT_RESTAURANT
    msg = exc_info.value.message
    assert "Paneer Butter Masala from Tadka Cafe 73" in msg
    assert "Pav Bhaji from Royal Darbar 61" in msg
    assert "replace cart" in msg.lower()
