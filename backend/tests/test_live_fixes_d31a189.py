"""Tests for d31a189 live fixes: browse vs order, LOCKED/SOFT allergens, replace, swap."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.agent.constraints import (
    extract_allergen_exclusions_classified,
    extract_allergen_relaxations,
    is_browse_only_intent,
    strip_dish_filler,
)
from app.agent.graph import build_genie_graph
from app.agent.options import extract_general_swap_item, is_bare_replace_cart_confirm
from app.agent.options_gate import load_catalog_index
from app.core.constants import ErrorCode
from app.core.errors import TwiggyError
from app.db.models import Base, Dish, Profile, Restaurant, User
from app.llm.router import LLMResponse, ToolCallSpec
from app.services import cart_service, order_service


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
        address_text="12 MG Road",
        lat=12.9716,
        lng=77.5946,
    )
    r1 = Restaurant(
        id="R073",
        name="Tadka Cafe 73",
        city=city,
        cuisine="North Indian",
        rating=4.4,
        price_band="mid",
        open_hours="09:00-23:00",
        is_open=True,
        lat=12.972,
        lng=77.595,
        description_raw="",
    )
    r2 = Restaurant(
        id="R097",
        name="Dosa Junction 97",
        city=city,
        cuisine="South Indian",
        rating=4.5,
        price_band="budget",
        open_hours="09:00-23:00",
        is_open=True,
        lat=12.973,
        lng=77.596,
        description_raw="",
    )
    d1 = Dish(
        id="D001",
        restaurant_id="R073",
        name="Kadai Paneer",
        veg_type="veg",
        jain_friendly=False,
        spice_level=3,
        allergens=["dairy"],
        price=260,
        prep_minutes=18,
        rating=4.4,
    )
    d2 = Dish(
        id="D002",
        restaurant_id="R097",
        name="Kadai Paneer",
        veg_type="veg",
        jain_friendly=False,
        spice_level=3,
        allergens=["dairy"],
        price=240,
        prep_minutes=15,
        rating=4.3,
    )
    db.add_all([profile, r1, r2, d1, d2])
    db.commit()
    return db, profile


# ---------------------------------------------------------------------------
# 1. Browse vs Order intent
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("msg", ["paneer", "options for paneer", "show me biryani"])
def test_browse_intent_blocks_add_to_cart(msg: str) -> None:
    assert is_browse_only_intent(msg) is True

    emitted: list[tuple[str, dict[str, Any]]] = []
    called_tools: list[str] = []

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            called_tools.append(name)
            idx = load_catalog_index()
            term = "biryani" if "biryani" in msg else "paneer"
            matches = [
                (did, m)
                for did, m in idx.items()
                if m["veg_type"] == "veg" and term in m["name"].lower()
            ][:2]
            return False, {
                "restaurants": [
                    {
                        "id": m["restaurant_id"],
                        "name": m["restaurant_name"],
                        "cuisine": m["cuisine"],
                        "is_open": True,
                        "eta_minutes": 22,
                        "matching_dishes": [
                            {
                                "id": did,
                                "name": m["name"],
                                "price": m["price"],
                                "spice_level": m["spice_level"],
                                "rating": m["rating"],
                                "eta_minutes": 22,
                                "allergens": m["allergens"],
                            }
                        ],
                    }
                    for did, m in matches
                ]
            }

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("Browse turn should return cards without calling LLM/add_to_cart")

    async def emit(ev: str, data: dict[str, Any]) -> None:
        emitted.append((ev, data))

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": msg,
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Hyderabad" if "biryani" in msg else "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "add_to_cart" not in called_tools
    assert "preview_order" not in called_tools
    assert "Tap one to add it." in str(out.get("final_reply") or "")
    assert any(ev == "options" and data.get("options") for ev, data in emitted)


@pytest.mark.parametrize(
    "msg",
    [
        "get me paneer",
        "order paneer butter masala from chaat house 49",
        "chicken biryani for two",
    ],
)
def test_order_intent_is_not_browse_only(msg: str) -> None:
    assert is_browse_only_intent(msg) is False


# ---------------------------------------------------------------------------
# 2. LOCKED vs SOFT allergen exclusions
# ---------------------------------------------------------------------------


def test_allergen_classification_and_relaxation_helpers() -> None:
    assert extract_allergen_exclusions_classified("gluten free options") == ([], ["gluten"])
    assert extract_allergen_exclusions_classified("allergic to gluten") == (["gluten"], [])
    assert extract_allergen_exclusions_classified("can't eat peanuts") == (["peanut"], [])
    assert extract_allergen_exclusions_classified("no dairy please") == ([], ["dairy"])
    assert extract_allergen_relaxations("allow gluten") == ["gluten"]
    assert extract_allergen_relaxations("gluten is fine") == ["gluten"]
    assert extract_allergen_relaxations("remove the gluten filter") == ["gluten"]
    assert strip_dish_filler("a dosa option") == "dosa"


def test_soft_gluten_free_overridden_by_chole_bhature_with_note() -> None:
    idx = load_catalog_index()
    cb_id, cb = next(
        (did, m)
        for did, m in idx.items()
        if m["city"] == "Delhi"
        and m["veg_type"] == "veg"
        and "chole bhature" in m["name"].lower()
        and "gluten" in m["allergens"]
    )
    emitted: list[tuple[str, dict[str, Any]]] = []

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            # Ensure overridden soft allergen 'gluten' is NOT passed to search_restaurants.
            assert "gluten" not in (args.get("exclude_allergens") or [])
            return False, {
                "restaurants": [
                    {
                        "id": cb["restaurant_id"],
                        "name": cb["restaurant_name"],
                        "cuisine": cb["cuisine"],
                        "is_open": True,
                        "eta_minutes": 22,
                        "matching_dishes": [
                            {
                                "id": cb_id,
                                "name": cb["name"],
                                "price": cb["price"],
                                "spice_level": cb["spice_level"],
                                "rating": cb["rating"],
                                "eta_minutes": 22,
                                "allergens": cb["allergens"],
                            }
                        ],
                    }
                ]
            }

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("Browse turn returns directly")

    async def emit(ev: str, data: dict[str, Any]) -> None:
        emitted.append((ev, data))

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "chole bhature",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "locked_session_allergens": [],
                "soft_session_allergens": ["gluten"],
                "session_allergens": ["gluten"],
                "cart": {"items": [], "total": 0},
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    opt_events = [data["options"] for ev, data in emitted if ev == "options"]
    assert opt_events and opt_events[-1][0]["dish_id"] == cb_id
    assert "gluten" in opt_events[-1][0]["allergens"]
    assert "gluten" in str(out.get("final_reply") or "").lower()
    # Soft preference remains persisted for future turns.
    assert "gluten" in (out.get("soft_session_allergens") or [])


def test_locked_gluten_allergy_refuses_chole_bhature() -> None:
    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            return False, {"restaurants": []}

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("Should hit not_found path")

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "chole bhature",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "locked_session_allergens": ["gluten"],
                "soft_session_allergens": [],
                "session_allergens": ["gluten"],
                "cart": {"items": [], "total": 0},
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert out.get("alternatives_only") is True
    assert "chole bhature" in str(out.get("final_reply") or "").lower()


def test_allow_gluten_clears_soft_filter_only() -> None:
    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    class _Dummy:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            return False, {}

        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("0 LLM calls")

    graph = build_genie_graph(mcp_client=_Dummy(), llm_router=_Dummy(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "allow gluten",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "locked_session_allergens": [],
                "soft_session_allergens": ["gluten"],
                "session_allergens": ["gluten"],
                "cart": {"items": [], "total": 0},
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert out.get("soft_session_allergens") == []
    assert out.get("session_allergens") == []
    assert out.get("final_reply") == (
        "Okay, gluten is allowed again. If you're allergic, update your profile."
    )


# ---------------------------------------------------------------------------
# 3. Cross-restaurant refusal names real dishes/restaurants + bare "replace cart"
# ---------------------------------------------------------------------------


def test_cross_restaurant_refusal_names_real_dishes_and_bare_replace_cart_switches() -> None:
    db, profile = _make_db()
    cart_service.add_to_cart(db, profile, dish_id="D001", quantity=1)
    with pytest.raises(TwiggyError) as exc_info:
        cart_service.add_to_cart(db, profile, dish_id="D002", quantity=1, replace_cart=False)
    msg = exc_info.value.message
    assert exc_info.value.code == ErrorCode.DIFFERENT_RESTAURANT
    assert "Kadai Paneer from Tadka Cafe 73" in msg
    assert "Kadai Paneer from Dosa Junction 97" in msg
    assert "<dish>" not in msg and "<restaurant>" not in msg
    assert "replace cart" in msg.lower()

    # Bare "yes" must NOT be treated as replace cart confirm.
    assert is_bare_replace_cart_confirm("yes") is False
    assert is_bare_replace_cart_confirm("replace cart") is True
    assert is_bare_replace_cart_confirm("switch") is True
    assert is_bare_replace_cart_confirm("yes switch") is True

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            if name == "add_to_cart":
                return False, cart_service.add_to_cart(db, profile, **args)
            if name == "preview_order":
                return False, order_service.preview_order(db, profile, **args)
            return False, {}

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("0 LLM calls")

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    cur_cart = cart_service.view_cart(db, profile)
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "replace cart",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "pending_replace_dish_id": "D002",
                "cart": cur_cart,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    after = cart_service.view_cart(db, profile)
    assert after["restaurant_id"] == "R097"
    assert after["items"][0]["dish_id"] == "D002"


# ---------------------------------------------------------------------------
# 4. Swap cart line vs replace cart with filler words ("a dosa option")
# ---------------------------------------------------------------------------


def test_replace_my_kadai_paneer_with_dosa_option_shows_dosa_cards() -> None:
    assert extract_general_swap_item("replace my kadai paneer with a dosa option") == (
        "kadai paneer",
        "a dosa option",
    )
    emitted: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    class _NoLLM:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            return False, {}

        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("0 LLM calls")

    graph = build_genie_graph(mcp_client=_NoLLM(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "replace my kadai paneer with a dosa option",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {
                    "version": 1,
                    "restaurant_id": "R073",
                    "restaurant_name": "Tadka Cafe 73",
                    "total": 260,
                    "items": [{"dish_id": "D001", "name": "Kadai Paneer", "quantity": 1}],
                },
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert emitted and emitted[-1]
    assert all("dosa" in c["name"].lower() for c in emitted[-1])
    assert "dosa" in str(out.get("final_reply") or "").lower()


def test_replace_my_cart_with_dosa_option_bengaluru() -> None:
    emitted: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    class _NoLLM:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            return False, {}

        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("0 LLM calls")

    graph = build_genie_graph(mcp_client=_NoLLM(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "replace my cart with a dosa option",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {
                    "version": 1,
                    "restaurant_id": "R073",
                    "restaurant_name": "Tadka Cafe 73",
                    "total": 260,
                    "items": [{"dish_id": "D001", "name": "Kadai Paneer", "quantity": 1}],
                },
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "couldn't find" not in str(out.get("final_reply") or "").lower()
    assert emitted and emitted[-1]
    assert all("dosa" in c["name"].lower() for c in emitted[-1])


def test_execute_tools_stores_pending_replace_dish_id_on_different_restaurant() -> None:
    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {"name": "add_to_cart", "parameters": {"type": "object"}},
                }
            ]

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            if name == "add_to_cart":
                return True, {
                    "code": "DIFFERENT_RESTAURANT",
                    "message": (
                        "Your cart has Kadai Paneer from Tadka Cafe 73. "
                        "Want to switch to Kadai Paneer from Dosa Junction 97?"
                    ),
                }
            return False, {}

    class _LLM:
        def __init__(self) -> None:
            self.step = 0

        async def complete(self, **kwargs: Any) -> LLMResponse:
            self.step += 1
            if self.step == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCallSpec(id="a1", name="add_to_cart", arguments={"dish_id": "D0001"})
                    ],
                    provider="mock",
                    model="m",
                    input_tokens=10,
                    output_tokens=5,
                    latency_ms=1,
                )
            return LLMResponse(
                content=(
                    "Your cart has Kadai Paneer from Tadka Cafe 73. "
                    "Say 'replace cart' to switch."
                ),
                tool_calls=[],
                provider="mock",
                model="m",
                input_tokens=10,
                output_tokens=5,
                latency_ms=1,
            )

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_LLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "add Kadai Paneer from Dosa Junction 97",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"version": 1, "items": [{"dish_id": "D0003", "name": "Rava Upma"}]},
                "last_options": [{"dish_id": "D0001", "name": "Kadai Paneer"}],
                "tool_trace": [],
            }
        )
    )
    assert out.get("pending_replace_dish_id") == "D0001"
