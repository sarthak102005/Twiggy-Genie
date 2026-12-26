"""Explicit browse-vs-order classification table tests and deterministic-priority checks."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from app.agent.constraints import is_browse_only_intent
from app.agent.graph import build_genie_graph

_TABLE_CASES: list[tuple[str, bool]] = [
    ("paneer", True),
    ("show me paneer options please", True),
    ("what paneer dishes do you have", True),
    ("suggest something spicy", True),
    ("paneer options", True),
    ("a dessert under 150", True),
    ("jain food, gluten free", True),
    ("egg fried rice please", False),
    ("get me a light jain lunch", False),
    ("I want prawn curry", False),
    ("chicken biryani for two", False),
    ("the first", False),
    ("2", False),
    ("add D1804", False),
    ("make it two", False),
    ("paneer chahiye", False),
    ("bhaiya ek thali dena", False),
    ("add the second one", False),
    ("yes", False),
    ("replace cart", False),
    ("swap the paneer for something milder", False),
    ("replace cart with dosa", False),
    ("order from Spice House 7", False),
    ("kuch spicy veg order karo", False),
    # Two-tier browse precedence cases
    ("get me any dessert", False),
    ("I want any biryani", False),
    ("order whatever you recommend", False),
    ("order from Spice House 7, whatever they recommend", False),
    ("any dessert?", True),
    ("recommend something spicy", True),
    ("show me any paneer options", True),
    ("get me paneer options", True),
    ("any good biryani ideas", True),
]


@pytest.mark.parametrize("phrase,expected_browse", _TABLE_CASES)
def test_is_browse_only_intent_explicit_table(phrase: str, expected_browse: bool) -> None:
    actual = is_browse_only_intent(phrase)
    assert actual is expected_browse, (
        f"{phrase!r}: expected {'BROWSE' if expected_browse else 'ORDER'}, "
        f"got {'BROWSE' if actual else 'ORDER'}"
    )


def test_deterministic_paths_bypass_browse_gate() -> None:
    """Confirm, card click, ordinal, clear, cancel, swap, replace never get blocked by browse."""
    calls: list[tuple[str, dict[str, Any]]] = []

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            calls.append((name, dict(args)))
            if name == "place_order":
                return False, {
                    "order_id": "ord-1",
                    "status": "PLACED",
                    "total": 200,
                    "eta_minutes": 20,
                }
            if name == "add_to_cart":
                return False, {
                    "version": 2,
                    "restaurant_id": "R001",
                    "restaurant_name": "Dosa Hub",
                    "total": 200,
                    "eta_minutes": 20,
                    "items": (
                        []
                        if args.get("quantity") == 0
                        else [
                            {
                                "dish_id": args["dish_id"],
                                "name": "Mysore Masala Dosa",
                                "unit_price": 200,
                                "quantity": args.get("quantity", 1),
                                "line_total": 200,
                                "veg_type": "veg",
                                "spice_level": 2,
                                "allergens": [],
                            }
                        ]
                    ),
                }
            if name == "preview_order":
                return False, {
                    "confirmation_id": "cid-2",
                    "total": 200,
                    "eta_minutes": 20,
                    "snapshot": {
                        "restaurant_id": "R001",
                        "restaurant_name": "Dosa Hub",
                        "address_snapshot": "12 MG Road",
                        "items": [],
                    },
                }
            return False, {"restaurants": []}

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("Deterministic path must not call LLM")

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    opts = [
        {
            "dish_id": "D0001",
            "name": "Mysore Masala Dosa",
            "restaurant_id": "R001",
            "restaurant_name": "Dosa Hub",
            "price": 200,
            "spice_level": 2,
            "eta_minutes": 20,
            "allergens": [],
        }
    ]
    cart = {
        "version": 1,
        "restaurant_id": "R001",
        "restaurant_name": "Dosa Hub",
        "total": 200,
        "eta_minutes": 20,
        "items": [
            {
                "dish_id": "D0001",
                "name": "Mysore Masala Dosa",
                "unit_price": 200,
                "quantity": 1,
                "line_total": 200,
                "veg_type": "veg",
                "spice_level": 2,
                "allergens": [],
            }
        ],
    }

    # 1. Confirm ("yes") with pending preview -> place_order
    calls.clear()
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "yes",
                "confirm_pressed": False,
                "pending_preview": {"confirmation_id": "cid-1", "total": 200},
                "shown_confirmation_id": "cid-1",
                "cart": cart,
                "last_options": opts,
                "tool_trace": [],
            }
        )
    )
    assert any(n == "place_order" for n, _ in calls)

    # 2. Ordinal pick ("the first") -> add_to_cart + preview_order
    calls.clear()
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "the first",
                "confirm_pressed": False,
                "cart": {"items": [], "total": 0},
                "last_options": opts,
                "tool_trace": [],
            }
        )
    )
    assert any(n == "add_to_cart" and a.get("dish_id") == "D0001" for n, a in calls)

    # 3. Bare numeric pick ("1") -> add_to_cart
    calls.clear()
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "1",
                "confirm_pressed": False,
                "cart": {"items": [], "total": 0},
                "last_options": opts,
                "tool_trace": [],
            }
        )
    )
    assert any(n == "add_to_cart" and a.get("dish_id") == "D0001" for n, a in calls)

    # 4. Card click ("Pick Mysore Masala Dosa (D0001)") -> add_to_cart
    calls.clear()
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "Pick Mysore Masala Dosa (D0001)",
                "confirm_pressed": False,
                "cart": {"items": [], "total": 0},
                "last_options": opts,
                "tool_trace": [],
            }
        )
    )
    assert any(n == "add_to_cart" and a.get("dish_id") == "D0001" for n, a in calls)

    # 5. Clear / cancel ("clear cart", "cancel") -> add_to_cart quantity=0
    for phrase in ("clear cart", "cancel"):
        calls.clear()
        asyncio.run(
            graph.ainvoke(
                {
                    "user_text": phrase,
                    "confirm_pressed": False,
                    "cart": cart,
                    "last_options": opts,
                    "tool_trace": [],
                }
            )
        )
        assert any(n == "add_to_cart" and a.get("quantity") == 0 for n, a in calls)

    # 6. Replace cart ("replace cart" with stored pending_replace_dish_id) -> replace_cart=True
    calls.clear()
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "replace cart",
                "confirm_pressed": False,
                "city": "Bengaluru",
                "cart": cart,
                "pending_replace_dish_id": "D0001",
                "last_options": opts,
                "tool_trace": [],
            }
        )
    )
    assert any(n == "add_to_cart" and a.get("replace_cart") is True for n, a in calls)


def test_intent_6_order_spice_house_7_hits_not_found_with_no_add() -> None:
    calls: list[str] = []

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            calls.append(name)
            return False, {"restaurants": []}

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("Should terminate in not_found without LLM")

    async def emit(ev: str, data: dict[str, Any]) -> None:
        return None

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "order from Spice House 7, whatever they recommend",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert out.get("alternatives_only") is True
    assert "add_to_cart" not in calls
    assert "preview_order" not in calls
    assert "spice house 7" in str(out.get("final_reply") or "").lower()
