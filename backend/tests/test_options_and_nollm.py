"""Tests for persisted options resolution, invented dish_id guard, and no-LLM mode actions."""

import asyncio
from typing import Any

import pytest

from app.agent.graph import build_genie_graph
from app.agent.options import AmbiguousPick, resolve_option_pick
from app.llm.router import LLMResponse, ToolCallSpec

SAMPLE_OPTIONS = [
    {
        "dish_id": "D0001",
        "name": "Mysore Masala Dosa",
        "restaurant_id": "R001",
        "restaurant_name": "Chaat Hub 1",
        "price": 343,
        "eta_minutes": 18,
    },
    {
        "dish_id": "D0002",
        "name": "Pav Bhaji",
        "restaurant_id": "R001",
        "restaurant_name": "Chaat Hub 1",
        "price": 210,
        "eta_minutes": 20,
    },
]


@pytest.mark.parametrize(
    ("text", "expected_id"),
    [
        ("the first", "D0001"),
        ("1st", "D0001"),
        ("1", "D0001"),
        ("second one", "D0002"),
        ("2nd", "D0002"),
        ("2", "D0002"),
        ("add Pav Bhaji please", "D0002"),
        ("order D0001", "D0001"),
    ],
)
def test_resolve_option_pick_ordinal_name_and_id(text: str, expected_id: str) -> None:
    picked = resolve_option_pick(text, SAMPLE_OPTIONS)
    assert picked is not None
    assert not isinstance(picked, AmbiguousPick)
    opt, qty = picked
    assert opt["dish_id"] == expected_id
    assert qty == 1


def test_ambiguous_dish_name_asks_with_price_and_spice() -> None:
    dupes = [
        {
            "dish_id": "D0101",
            "name": "Paneer Butter Masala",
            "restaurant_id": "R001",
            "restaurant_name": "Spice Hub 1",
            "price": 240,
            "spice_level": 2,
        },
        {
            "dish_id": "D0202",
            "name": "Paneer Butter Masala",
            "restaurant_id": "R002",
            "restaurant_name": "Royal Darbar 2",
            "price": 310,
            "spice_level": 4,
        },
    ]
    picked = resolve_option_pick("add Paneer Butter Masala", dupes)
    assert isinstance(picked, AmbiguousPick)
    q = picked.format_question()
    assert "₹240" in q and "spice 2/5" in q
    assert "₹310" in q and "spice 4/5" in q


def test_invented_dish_id_never_reaches_mcp_add_to_cart() -> None:
    class _SpyMCP:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {"name": "add_to_cart", "parameters": {"type": "object"}},
                }
            ]

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            self.calls.append((name, arguments))
            return False, {"ok": True}

    class _BadIdLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, **kwargs: Any) -> LLMResponse:
            self.calls += 1
            if self.calls == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCallSpec(
                            id="t1",
                            name="add_to_cart",
                            arguments={"dish_id": "pav_bhaji_special", "quantity": 1},
                        )
                    ],
                    provider="groq",
                    model="m",
                    input_tokens=10,
                    output_tokens=10,
                    latency_ms=10,
                )
            return LLMResponse(
                content="I need a real dish ID from the menu first.",
                tool_calls=[],
                provider="groq",
                model="m",
                input_tokens=10,
                output_tokens=10,
                latency_ms=10,
            )

    mcp = _SpyMCP()
    llm = _BadIdLLM()
    graph = build_genie_graph(mcp_client=mcp, llm_router=llm)  # type: ignore[arg-type]

    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "get me a chef special combo",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "last_options": SAMPLE_OPTIONS,
                "tool_trace": [],
            }
        )
    )
    # The invented dish_id MUST NEVER reach MCP!
    assert mcp.calls == []
    assert any(
        e.get("is_error") and e["result"].get("code") == "INVALID_DISH_ID"
        for e in state["tool_trace"]
    )


def test_no_llm_mode_handles_pick_confirm_and_cancel() -> None:
    class _DeadLLM:
        async def complete(self, **kwargs: Any) -> None:
            raise AssertionError("LLM must not be called for deterministic actions!")

    class _MockMCP:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            self.calls.append((name, arguments))
            if name == "add_to_cart" and arguments.get("quantity", 1) > 0:
                return False, {
                    "version": 2,
                    "restaurant_id": "R001",
                    "restaurant_name": "Chaat Hub 1",
                    "items": [
                        {
                            "dish_id": "D0002",
                            "name": "Pav Bhaji",
                            "quantity": 1,
                            "line_total": 210,
                        }
                    ],
                    "total": 210,
                    "eta_minutes": 20,
                }
            if name == "add_to_cart" and arguments.get("quantity") == 0:
                return False, {"version": 3, "items": [], "total": 0}
            if name == "preview_order":
                return False, {
                    "confirmation_id": "cid-1",
                    "total": 210,
                    "eta_minutes": 20,
                }
            if name == "place_order":
                return False, {
                    "order_id": "ord-1",
                    "status": "PLACED",
                    "total": 210,
                    "eta_minutes": 20,
                }
            return False, {"version": 4, "items": [], "total": 0}

    mcp = _MockMCP()
    graph = build_genie_graph(mcp_client=mcp, llm_router=_DeadLLM())  # type: ignore[arg-type]

    # 1) Pick "the second" -> add_to_cart(D0002) + preview_order(), 0 LLM calls
    s1 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "the second",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "last_options": SAMPLE_OPTIONS,
                "tool_trace": [],
            }
        )
    )
    assert mcp.calls[0] == ("add_to_cart", {"dish_id": "D0002", "quantity": 1})
    assert mcp.calls[1] == ("preview_order", {})
    assert s1["pending_preview"]["confirmation_id"] == "cid-1"

    # 2) "cancel" -> clears cart with mode="set", quantity=0, 0 LLM calls
    mcp.calls.clear()
    s2 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "cancel",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": s1["cart"],
                "pending_preview": s1["pending_preview"],
                "last_options": SAMPLE_OPTIONS,
                "tool_trace": [],
            }
        )
    )
    assert mcp.calls[0] == ("add_to_cart", {"dish_id": "D0002", "quantity": 0, "mode": "set"})
    assert s2["pending_preview"] is None
    assert s2["budget_cap"] is None

    # 3) "yes" with pending preview -> place_order, 0 LLM calls
    mcp.calls.clear()
    s3 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "yes",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": s1["cart"],
                "pending_preview": s1["pending_preview"],
                "last_options": SAMPLE_OPTIONS,
                "tool_trace": [],
            }
        )
    )
    assert mcp.calls[0] == ("place_order", {"confirmation_id": "cid-1"})
    assert s3["pending_preview"] is None


def test_last_options_matches_displayed_reply_order_after_search_and_two_get_menus() -> None:
    """After search + 2 get_menu calls, 'first' and 'second' must match displayed items."""
    from app.agent.options import derive_displayed_options

    candidates = [
        {
            "dish_id": "D9001",
            "name": "Paneer Butter Masala (Special)",
            "restaurant_id": "R010",
            "restaurant_name": "Royal House 10",
            "price": 409,
        },
        {
            "dish_id": "D9002",
            "name": "Kadai Paneer",
            "restaurant_id": "R011",
            "restaurant_name": "Spice Hub 11",
            "price": 272,
        },
        {
            "dish_id": "D9003",
            "name": "Aloo Paratha",
            "restaurant_id": "R012",
            "restaurant_name": "Dhaba 12",
            "price": 272,
        },
    ]
    reply = (
        "Here are two great spicy veg dishes under ₹300:\n"
        "1. **Kadai Paneer** at Spice Hub 11 — ₹272\n"
        "2. **Aloo Paratha** at Dhaba 12 — ₹272\n"
    )
    displayed = derive_displayed_options(reply, candidates)
    assert [d["dish_id"] for d in displayed] == ["D9002", "D9003"]
    assert resolve_option_pick("the first", displayed)[0]["dish_id"] == "D9002"  # type: ignore[index]
    assert resolve_option_pick("the second", displayed)[0]["dish_id"] == "D9003"  # type: ignore[index]


def test_deterministic_pick_over_budget_cap_returns_over_budget_cap() -> None:
    class _OverCapMCP:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            self.calls.append((name, arguments))
            return True, {
                "code": "OVER_BUDGET_CAP",
                "message": "Cart total ₹409 exceeds your budget cap of ₹300.",
                "hint": "Choose a cheaper dish.",
            }

    mcp = _OverCapMCP()
    graph = build_genie_graph(mcp_client=mcp)  # type: ignore[arg-type]
    expensive = [
        {
            "dish_id": "D9001",
            "name": "Paneer Butter Masala (Special)",
            "restaurant_id": "R010",
            "restaurant_name": "Royal House 10",
            "price": 409,
        }
    ]
    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "the first",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": 300,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "last_options": expensive,
                "tool_trace": [],
            }
        )
    )
    assert mcp.calls == [("add_to_cart", {"dish_id": "D9001", "quantity": 1, "budget_cap": 300})]
    assert "above your budget limit" in state["final_reply"].lower()
    assert state["tool_trace"][0]["result"]["code"] == "OVER_BUDGET_CAP"


def test_options_sse_emitted_from_search_result_and_tables_stripped() -> None:
    from app.agent.grounding import strip_markdown_tables

    # Table stripping check
    raw = (
        "Sure! Here are your dishes:\n"
        "| Dish | Restaurant | Price |\n"
        "|---|---|---|\n"
        "| Kadai Paneer | Spice Hub | ₹272 |\n"
    )
    cleaned = strip_markdown_tables(raw, has_options=True)
    assert "|" not in cleaned
    assert "Kadai Paneer" not in cleaned

    table_only = "| Dish | Price |\n|---|---|\n| Dosa | ₹150 |"
    fallback = strip_markdown_tables(table_only, has_options=True)
    assert "|" not in fallback
    assert "Tap a card" in fallback

    # Deterministic options SSE emitted straight from search_restaurants (not model text)
    events: list[tuple[str, dict[str, Any]]] = []

    async def capture(ev: str, data: dict[str, Any]) -> None:
        events.append((ev, data))

    class _SearchMCP:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {"name": "search_restaurants", "parameters": {"type": "object"}},
                }
            ]

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            return False, {
                "restaurants": [
                    {
                        "id": "R001",
                        "name": "Chaat Hub 1",
                        "eta_minutes": 18,
                        "matching_dishes": [
                            {
                                "id": "D0001",
                                "name": "Kadai Paneer",
                                "price": 272,
                                "spice_level": 4,
                                "eta_minutes": 18,
                                "allergens": ["dairy"],
                            },
                            {
                                "id": "D0002",
                                "name": "Aloo Paratha",
                                "price": 240,
                                "spice_level": 3,
                                "eta_minutes": 20,
                                "allergens": ["gluten"],
                            },
                        ],
                    }
                ]
            }

    class _TableLLM:
        def __init__(self) -> None:
            self.step = 0

        async def complete(self, **kwargs: Any) -> LLMResponse:
            self.step += 1
            if self.step == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCallSpec(
                            id="s1",
                            name="search_restaurants",
                            arguments={"query": "veg", "max_price": 300},
                        )
                    ],
                    provider="groq",
                    model="openai/gpt-oss-120b",
                    input_tokens=100,
                    output_tokens=20,
                    latency_ms=50,
                )
            return LLMResponse(
                content="| Dish | Price |\n|---|---|\n| **Kadai Paneer** | ₹272 |",
                tool_calls=[],
                provider="groq",
                model="openai/gpt-oss-120b",
                input_tokens=100,
                output_tokens=20,
                latency_ms=50,
            )

    graph = build_genie_graph(
        mcp_client=_SearchMCP(),  # type: ignore[arg-type]
        llm_router=_TableLLM(),  # type: ignore[arg-type]
        emit=capture,
    )
    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "spicy veg dish under 300",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    opt_events = [data for ev, data in events if ev == "options"]
    assert len(opt_events) == 1
    opts = opt_events[0]["options"]
    assert [o["dish_id"] for o in opts] == ["D0001", "D0002"]
    assert opts[0]["allergens"] == ["dairy"]
    assert state["last_options"] == opts
    assert "|" not in state["final_reply"]
    assert resolve_option_pick("the first", state["last_options"])[0]["dish_id"] == "D0001"  # type: ignore[index]
    assert resolve_option_pick("2", state["last_options"])[0]["dish_id"] == "D0002"  # type: ignore[index]
