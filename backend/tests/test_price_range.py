"""Tests for optional min_price, price-range extraction, card filtering, and MCP contract."""

from __future__ import annotations

import asyncio
from typing import Any

from app.agent.constraints import extract_price_range_update
from app.agent.graph import build_genie_graph
from app.llm.router import LLMResponse, ToolCallSpec
from app.mcp.server import mcp_server


class _MixedPriceMcp:
    """Returns street food below ₹300 AND thalis at ₹395 unless min_price filters them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {"name": "search_restaurants", "parameters": {"type": "object"}},
            }
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        self.calls.append((name, dict(arguments)))
        if name == "search_restaurants":
            lo = arguments.get("min_price")
            hi = arguments.get("max_price")
            max_eta = arguments.get("max_eta_min")
            q = str(arguments.get("query") or "").lower()
            all_dishes = [
                {
                    "id": "D001",
                    "name": "Pav Bhaji",
                    "price": 92,
                    "spice_level": 2,
                    "eta_minutes": 18,
                    "allergens": [],
                },
                {
                    "id": "D002",
                    "name": "Pav Bhaji (Special)",
                    "price": 115,
                    "spice_level": 3,
                    "eta_minutes": 20,
                    "allergens": [],
                },
                {
                    "id": "D003",
                    "name": "Pani Puri",
                    "price": 92,
                    "spice_level": 3,
                    "eta_minutes": 15,
                    "allergens": [],
                },
                {
                    "id": "D004",
                    "name": "Chole Bhature",
                    "price": 272,
                    "spice_level": 3,
                    "eta_minutes": 22,
                    "allergens": [],
                },
                {
                    "id": "D005",
                    "name": "Veg Thali",
                    "price": 395,
                    "spice_level": 2,
                    "eta_minutes": 24,
                    "allergens": [],
                },
                {
                    "id": "D006",
                    "name": "Deluxe Thali",
                    "price": 395,
                    "spice_level": 2,
                    "eta_minutes": 38,
                    "allergens": [],
                },
            ]
            matched = [
                d
                for d in all_dishes
                if (not q or q in d["name"].lower())
                and (lo is None or d["price"] >= int(lo))
                and (hi is None or d["price"] <= int(hi))
                and (max_eta is None or d["eta_minutes"] <= int(max_eta))
            ]
            if not matched:
                return False, {"restaurants": []}
            return False, {
                "restaurants": [
                    {
                        "id": "R010",
                        "name": "Delhi Kitchen 10",
                        "cuisine": "North Indian",
                        "eta_minutes": 24,
                        "matching_dishes": matched,
                    }
                ]
            }
        return False, {}


class _OneSearchLLM:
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
                        # Deliberately omit min_price/max_eta_min to prove graph injects them
                        arguments={"limit": 3},
                    )
                ],
                provider="mock",
                model="mock-1",
                input_tokens=40,
                output_tokens=10,
                latency_ms=5,
            )
        return LLMResponse(
            content="Here are Veg Thali options from Delhi Kitchen 10 for ₹395.",
            tool_calls=[],
            provider="mock",
            model="mock-1",
            input_tokens=40,
            output_tokens=10,
            latency_ms=5,
        )


def test_price_range_extraction_variants() -> None:
    # Exact screenshot prompt
    assert extract_price_range_update(
        "Explicitly show me the options that are above 300 but below 500"
    ) == (True, 300, True, 500)
    assert extract_price_range_update("between 300 and 500") == (True, 300, True, 500)
    assert extract_price_range_update("300 to 500") == (True, 300, True, 500)
    assert extract_price_range_update("300-500") == (True, 300, True, 500)
    assert extract_price_range_update("over 400") == (True, 400, False, None)
    assert extract_price_range_update("300 se upar aur 500 tak") == (True, 300, True, 500)
    assert extract_price_range_update("500 se neeche") == (False, None, True, 500)
    assert extract_price_range_update("no minimum") == (True, None, False, None)


def test_screenshot_message_filters_out_sub_300_cards_and_honors_eta_cap() -> None:
    mcp = _MixedPriceMcp()
    emitted_opts: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted_opts.append(list(data.get("options") or []))

    graph = build_genie_graph(mcp_client=mcp, llm_router=_OneSearchLLM(), emit=emit)  # type: ignore[arg-type]
    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "Explicitly show me the options that are above 300 but below 500",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "max_eta_min": 30,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )

    assert state["min_price"] == 300
    assert state["budget_cap"] == 500
    # Graph injected both bounds and active ETA cap into search_restaurants
    args = mcp.calls[0][1]
    assert args["min_price"] == 300
    assert args["max_price"] == 500
    assert args["max_eta_min"] == 30
    # Only ₹395 thali with ETA 24 survives (no ₹92/₹115 street food, no 38-min Deluxe Thali)
    assert len(emitted_opts) == 1
    assert [o["dish_id"] for o in emitted_opts[0]] == ["D005"]
    assert all(300 <= int(o["price"]) <= 500 for o in state["last_options"])


def test_empty_range_reports_nearest_outside_prices() -> None:
    mcp = _MixedPriceMcp()
    graph = build_genie_graph(mcp_client=mcp, llm_router=_OneSearchLLM())  # type: ignore[arg-type]
    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "thali between 300 and 350",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    reply = str(state["final_reply"])
    assert "Nothing between ₹300 and ₹350" in reply
    assert "₹395" in reply


def test_no_minimum_clears_only_min_price_and_blocks_pick_below_min() -> None:
    mcp = _MixedPriceMcp()
    graph = build_genie_graph(mcp_client=mcp, llm_router=_OneSearchLLM())  # type: ignore[arg-type]

    cleared = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "no minimum",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "min_price": 300,
                "budget_cap": 500,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "last_search": {"kind": "dish", "value": "thali"},
                "tool_trace": [],
            }
        )
    )
    assert cleared["min_price"] is None
    assert cleared["budget_cap"] == 500
    assert "Minimum price cleared." in cleared["final_reply"]

    # Deterministic pick below min_price is blocked
    blocked = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "the first",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "min_price": 300,
                "budget_cap": 500,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [
                    {
                        "dish_id": "D001",
                        "name": "Pav Bhaji",
                        "restaurant_name": "Delhi Kitchen 10",
                        "price": 92,
                        "eta_minutes": 18,
                    }
                ],
                "tool_trace": [],
            }
        )
    )
    assert "below your ₹300 minimum" in blocked["final_reply"]


def test_mcp_tool_list_has_8_tools_and_optional_min_price() -> None:
    tools = asyncio.run(mcp_server.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
    search_tool = next(t for t in tools if t.name == "search_restaurants")
    props = (search_tool.input_schema or {}).get("properties") or {}
    assert "min_price" in props
    assert "min_price" not in ((search_tool.input_schema or {}).get("required") or [])
    preview_tool = next(t for t in tools if t.name == "preview_order")
    assert not ((preview_tool.input_schema or {}).get("required") or [])
    add_tool = next(t for t in tools if t.name == "add_to_cart")
    assert (add_tool.input_schema or {}).get("required") == ["dish_id"]
