"""Tests for deterministic quantity edits and restaurant-menu browse (0 LLM calls)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.agent.graph import build_genie_graph
from app.agent.restaurant_menu import extract_restaurant_browse
from app.core.constants import ErrorCode
from app.core.errors import TwiggyError
from app.db.models import Base, Dish, Profile, Restaurant, User
from app.services import cart_service, catalog_service, order_service


def _make_db(
    *, diet: str = "veg", allergens: list[str] | None = None, city: str = "Bengaluru"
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
        address_text="12 MG Road, Bengaluru",
        lat=12.9716,
        lng=77.5946,
    )
    r73 = Restaurant(
        id="R073",
        name="Tadka Cafe 73",
        city="Bengaluru",
        cuisine="North Indian",
        rating=4.5,
        price_band="mid",
        open_hours="09:00-23:00",
        is_open=True,
        lat=12.972,
        lng=77.595,
        description_raw="",
    )
    r13 = Restaurant(
        id="R013",
        name="Spice Junction 13",
        city="Bengaluru",
        cuisine="South Indian",
        rating=4.2,
        price_band="budget",
        open_hours="09:00-23:00",
        is_open=False,
        lat=12.973,
        lng=77.596,
        description_raw="",
    )
    d1 = Dish(
        id="D1801",
        restaurant_id="R073",
        name="Paneer Butter Masala",
        veg_type="veg",
        jain_friendly=False,
        spice_level=2,
        allergens=["dairy"],
        price=260,
        prep_minutes=18,
        rating=4.5,
    )
    d2 = Dish(
        id="D1802",
        restaurant_id="R073",
        name="Garlic Naan",
        veg_type="veg",
        jain_friendly=False,
        spice_level=1,
        allergens=["gluten", "dairy"],
        price=80,
        prep_minutes=10,
        rating=4.4,
    )
    d3 = Dish(
        id="D1803",
        restaurant_id="R073",
        name="Dal Tadka",
        veg_type="veg",
        jain_friendly=False,
        spice_level=2,
        allergens=[],
        price=190,
        prep_minutes=15,
        rating=4.3,
    )
    db.add_all([profile, r73, r13, d1, d2, d3])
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
            if name == "place_order":
                return False, order_service.place_order(self.db, self.profile, **args)
            if name == "get_menu":
                return False, catalog_service.get_menu(self.db, self.profile, **args)
            return False, {}
        except TwiggyError as exc:
            return True, exc.to_payload()


class _NoLLM:
    async def complete(self, **kwargs: Any) -> Any:
        raise AssertionError("Must stay deterministic (0 LLM calls)")


# ---------------------------------------------------------------------------
# 1. Deterministic quantity edits
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "msg,expected_qty",
    [
        ("make it 2", 2),
        ("make it 3", 3),
        ("add 2 more", 3),
        ("one more", 2),
        ("double it", 2),
        ("2 kar do", 2),
    ],
)
def test_quantity_edits_use_mode_set_and_invalidate_old_preview(
    msg: str, expected_qty: int
) -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D1801", quantity=1)
    old_preview = order_service.preview_order(db, profile)
    old_cid = old_preview["confirmation_id"]
    cur_cart = cart_service.view_cart(db, profile)
    mcp = _SvcMcp(db, profile)

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": msg,
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "locked_session_allergens": [],
                "soft_session_allergens": [],
                "session_allergens": [],
                "cart": cur_cart,
                "pending_preview": old_preview,
                "shown_confirmation_id": old_cid,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    add_call = next(a for n, a in mcp.calls if n == "add_to_cart")
    assert add_call["mode"] == "set"
    assert add_call["quantity"] == expected_qty
    after = cart_service.view_cart(db, profile)
    assert after["items"][0]["quantity"] == expected_qty
    assert after["version"] > cur_cart["version"]

    # Old confirmation id MUST be invalid
    with pytest.raises(TwiggyError) as exc_info:
        order_service.place_order(db, profile, confirmation_id=old_cid)
    assert exc_info.value.code in {ErrorCode.CONFIRMATION_INVALID, ErrorCode.CART_CHANGED}

    # Bare "yes" after edit confirms the NEW preview only
    new_preview = out["pending_preview"]
    assert new_preview["confirmation_id"] != old_cid
    out_yes = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "yes",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "cart": after,
                "pending_preview": new_preview,
                "shown_confirmation_id": out["shown_confirmation_id"],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert any(n == "place_order" for n, _ in mcp.calls)
    assert out_yes.get("pending_preview") is None


def test_quantity_edit_remove_named_over20_and_multi_line_clarify() -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D1801", quantity=1)
    mcp = _SvcMcp(db, profile)

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]

    # make it 25 -> refused plainly
    out_25 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "make it 25",
                "confirm_pressed": False,
                "cart": cart_service.view_cart(db, profile),
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "20" in str(out_25.get("final_reply") or "")
    assert cart_service.view_cart(db, profile)["items"][0]["quantity"] == 1

    # Add second line: "make it 2" must ask which one
    cart_service.add_to_cart(db, profile, dish_id="D1802", quantity=1)
    two_cart = cart_service.view_cart(db, profile)
    out_amb = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "make it 2",
                "confirm_pressed": False,
                "cart": two_cart,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "which item" in str(out_amb.get("final_reply") or "").lower()
    assert "Paneer Butter Masala" in str(out_amb.get("final_reply") or "")
    assert "Garlic Naan" in str(out_amb.get("final_reply") or "")

    # Named line: "make the paneer 3" targets Paneer Butter Masala only
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "make the paneer 3",
                "confirm_pressed": False,
                "cart": two_cart,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    by_id = {it["dish_id"]: it["quantity"] for it in cart_service.view_cart(db, profile)["items"]}
    assert by_id == {"D1801": 3, "D1802": 1}

    # make it 0 removes line
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "remove the naan",
                "confirm_pressed": False,
                "cart": cart_service.view_cart(db, profile),
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert [it["dish_id"] for it in cart_service.view_cart(db, profile)["items"]] == ["D1801"]

    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "make it 0",
                "confirm_pressed": False,
                "cart": cart_service.view_cart(db, profile),
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert cart_service.view_cart(db, profile)["items"] == []


# ---------------------------------------------------------------------------
# 2. Deterministic restaurant-menu browse
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "msg",
    [
        "show me Tadka Cafe 73",
        "menu of Tadka Cafe 73",
        "Tadka Cafe 73 menu",
        "what does Tadka Cafe 73 have",
        "items from Tadka Cafe 73",
        "options from Tadka Cafe 73",
        "Tadka Cafe 73",
        "Tadka Cafe 73 ka menu",
    ],
)
def test_restaurant_browse_variants_and_hidden_count(msg: str) -> None:
    db, profile = _make_db(allergens=["gluten"])
    mcp = _SvcMcp(db, profile)
    emitted: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": msg,
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": ["gluten"],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert any(n == "get_menu" for n, _ in mcp.calls)
    assert not any(n == "add_to_cart" for n, _ in mcp.calls)
    reply = str(out.get("final_reply") or "")
    assert "Here's the menu at Tadka Cafe 73" in reply
    assert "1 dishes are hidden" in reply
    assert emitted and len(emitted[-1]) == 2  # D1801 and D1803; D1802 (gluten) hidden


def test_restaurant_browse_closed_other_city_and_order_stays_order() -> None:
    # "paneer from Tadka Cafe 73" is an ORDER, NOT a restaurant browse
    assert extract_restaurant_browse("paneer from Tadka Cafe 73") is None

    db_blr, p_blr = _make_db(city="Bengaluru")
    mcp_blr = _SvcMcp(db_blr, p_blr)

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    g_blr = build_genie_graph(mcp_client=mcp_blr, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out_closed = asyncio.run(
        g_blr.ainvoke(
            {
                "user_text": "show me Spice Junction 13",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "cart": {"items": [], "total": 0},
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "closed" in str(out_closed.get("final_reply") or "").lower()

    # Another city (Delhi user asks for Bengaluru's Tadka Cafe 73)
    db_del, p_del = _make_db(city="Delhi")
    mcp_del = _SvcMcp(db_del, p_del)
    g_del = build_genie_graph(mcp_client=mcp_del, llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out_city = asyncio.run(
        g_del.ainvoke(
            {
                "user_text": "menu of Tadka Cafe 73",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "cart": {"items": [], "total": 0},
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    r_city = str(out_city.get("final_reply") or "")
    assert "Bengaluru" in r_city
    assert "Delhi" in r_city
    assert "doesn't deliver" in r_city
