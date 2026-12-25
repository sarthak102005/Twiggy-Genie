"""Tests for is_sweet invariant, spice superlatives, sweet requests, and city availability."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from app.agent.constraints import (
    extract_spice_constraints,
    is_spiciest_request,
    is_sweet_request,
)
from app.agent.entity_resolver import find_cities_with_dish
from app.agent.graph import build_genie_graph
from app.llm.router import LLMResponse, ToolCallSpec
from app.services.catalog_service import is_sweet

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def test_data_invariant_sweet_equals_desserts_and_spice_le_1_is_not_sweet() -> None:
    rests = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    rest_by_id = {r["id"]: r for r in rests}

    assert len(dishes) == 3000
    sweet_dishes = [d for d in dishes if is_sweet(rest_by_id[d["restaurant_id"]]["cuisine"])]
    assert sweet_dishes
    # Every sweet dish belongs strictly to a Desserts restaurant and has spice 0..1
    for d in sweet_dishes:
        assert rest_by_id[d["restaurant_id"]]["cuisine"] == "Desserts"
        assert d["spice_level"] in (0, 1)

    # CRITICAL invariant: spice <= 1 does NOT imply sweet
    non_sweet_low_spice_open = [
        d
        for d in dishes
        if d["spice_level"] <= 1
        and rest_by_id[d["restaurant_id"]]["is_open"]
        and not is_sweet(rest_by_id[d["restaurant_id"]]["cuisine"])
    ]
    assert len(non_sweet_low_spice_open) >= 500


def test_spice_and_sweet_vocabulary() -> None:
    assert is_spiciest_request("Give me the spiciest options in my budget")
    assert is_spiciest_request("hottest veg dish")
    assert is_spiciest_request("most spicy food")
    assert is_spiciest_request("sabse teekha khana")

    assert extract_spice_constraints("spicy veg") == (3, None)
    assert extract_spice_constraints("tikha khana") == (3, None)
    assert extract_spice_constraints("very spicy") == (4, None)
    assert extract_spice_constraints("extra spicy") == (4, None)
    assert extract_spice_constraints("mild food") == (None, 1)
    assert extract_spice_constraints("kam teekha") == (None, 1)

    assert is_sweet_request("something sweet")
    assert is_sweet_request("mithai")
    assert is_sweet_request("meetha chahiye")
    assert extract_spice_constraints("something sweet") == (None, None)


def test_spiciest_options_return_only_max_spice_sorted_no_sweets() -> None:
    class _CatalogMcp:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            self.calls.append(dict(arguments))
            if arguments.get("exclude_sweets") is False:
                return False, {
                    "restaurants": [
                        {
                            "id": "R099",
                            "name": "Sweet House",
                            "cuisine": "Desserts",
                            "is_open": True,
                            "eta_minutes": 20,
                            "rating": 4.9,
                            "matching_dishes": [
                                {
                                    "id": "D999",
                                    "name": "Rasmalai",
                                    "price": 120,
                                    "spice_level": 0,
                                    "rating": 4.9,
                                    "eta_minutes": 20,
                                    "allergens": ["dairy"],
                                }
                            ],
                        }
                    ]
                }
            # Include a spice-5 dish AND a dessert (to verify code filters desserts out too)
            min_sp = arguments.get("min_spice")
            max_sp = arguments.get("max_spice")
            if min_sp == 5 and max_sp == 5:
                return False, {
                    "restaurants": [
                        {
                            "id": "R010",
                            "name": "Spice Hub",
                            "cuisine": "North Indian",
                            "is_open": True,
                            "eta_minutes": 25,
                            "rating": 4.5,
                            "matching_dishes": [
                                {
                                    "id": "D501",
                                    "name": "Fiery Paneer",
                                    "price": 320,
                                    "spice_level": 5,
                                    "rating": 4.2,
                                    "eta_minutes": 25,
                                    "allergens": ["dairy"],
                                },
                                {
                                    "id": "D502",
                                    "name": "Mirchi Chole",
                                    "price": 240,
                                    "spice_level": 5,
                                    "rating": 4.8,
                                    "eta_minutes": 22,
                                    "allergens": [],
                                },
                            ],
                        },
                        {
                            "id": "R088",
                            "name": "Sugar Palace",
                            "cuisine": "Desserts",
                            "is_open": True,
                            "eta_minutes": 18,
                            "rating": 5.0,
                            "matching_dishes": [
                                {
                                    "id": "D888",
                                    "name": "Gulab Jamun",
                                    "price": 110,
                                    "spice_level": 5,
                                    "rating": 5.0,
                                    "eta_minutes": 18,
                                    "allergens": ["dairy"],
                                }
                            ],
                        },
                    ]
                }
            return False, {"restaurants": []}

    class _NeverCallLLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            raise AssertionError("spiciest_node must run deterministically with 0 LLM calls")

    for city in ("Delhi", "Bengaluru"):
        mcp = _CatalogMcp()
        emitted: list[list[dict[str, Any]]] = []

        async def emit(
            ev: str, data: dict[str, Any], _out: list[list[dict[str, Any]]] = emitted
        ) -> None:
            if ev == "options":
                _out.append(list(data.get("options") or []))

        graph = build_genie_graph(mcp_client=mcp, llm_router=_NeverCallLLM(), emit=emit)  # type: ignore[arg-type]
        state = asyncio.run(
            graph.ainvoke(
                {
                    "user_text": "Give me the spiciest options in my budget",
                    "confirm_pressed": False,
                    "diet": "veg",
                    "city": city,
                    "profile_allergens": [],
                    "session_allergens": [],
                    "budget_cap": 500,
                    "cart": {"items": [], "total": 0},
                    "pending_preview": None,
                    "history": [],
                    "last_options": [],
                    "tool_trace": [],
                }
            )
        )
        assert mcp.calls[0]["exclude_sweets"] is True
        opts = emitted[0]
        # Sorted by spice desc then rating desc -> Mirchi Chole (4.8) before Fiery Paneer (4.2)
        assert [o["dish_id"] for o in opts] == ["D502", "D501"]
        assert all(o["spice_level"] == 5 for o in opts)
        assert all("gulab jamun" not in o["name"].lower() for o in opts)
        assert "spice 5/5" in state["final_reply"]
        assert "Mirchi Chole" in state["final_reply"]


def test_something_sweet_uses_desserts_cuisine_with_no_spice_filter() -> None:
    mcp_calls: list[dict[str, Any]] = []

    class _SweetMcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            mcp_calls.append(dict(arguments))
            return False, {
                "restaurants": [
                    {
                        "id": "R077",
                        "name": "Sweet Box 77",
                        "cuisine": "Desserts",
                        "is_open": True,
                        "eta_minutes": 20,
                        "matching_dishes": [
                            {
                                "id": "D771",
                                "name": "Rasmalai",
                                "price": 140,
                                "spice_level": 0,
                                "eta_minutes": 20,
                                "allergens": ["dairy"],
                            }
                        ],
                    }
                ]
            }

    class _ReplyLLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            return LLMResponse(
                content="Here is Rasmalai from Sweet Box 77 for ₹140.",
                tool_calls=[],
                provider="mock",
                model="mock-1",
                input_tokens=20,
                output_tokens=10,
                latency_ms=1,
            )

    graph = build_genie_graph(mcp_client=_SweetMcp(), llm_router=_ReplyLLM())  # type: ignore[arg-type]
    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "something sweet",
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
    assert mcp_calls[0]["cuisine"] == "Desserts"
    assert "min_spice" not in mcp_calls[0]
    assert "max_spice" not in mcp_calls[0]
    assert state["last_options"][0]["name"] == "Rasmalai"


def test_mild_and_spicy_exclude_sweets_in_execute_tools() -> None:
    mcp_calls: list[dict[str, Any]] = []

    class _ProbeMcp:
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
            mcp_calls.append(dict(arguments))
            return False, {"restaurants": []}

    for prompt in ("something mild", "something spicy"):
        mcp_calls.clear()

        class _SearchLLM:
            def __init__(self) -> None:
                self.n = 0

            async def complete(self, **kwargs: Any) -> LLMResponse:
                self.n += 1
                if self.n == 1:
                    return LLMResponse(
                        content="",
                        tool_calls=[
                            ToolCallSpec(id="s1", name="search_restaurants", arguments={"limit": 3})
                        ],
                        provider="mock",
                        model="mock-1",
                        input_tokens=20,
                        output_tokens=10,
                        latency_ms=1,
                    )
                return LLMResponse(
                    content="No matching dishes right now.",
                    tool_calls=[],
                    provider="mock",
                    model="mock-1",
                    input_tokens=20,
                    output_tokens=10,
                    latency_ms=1,
                )

        graph = build_genie_graph(mcp_client=_ProbeMcp(), llm_router=_SearchLLM())  # type: ignore[arg-type]
        asyncio.run(
            graph.ainvoke(
                {
                    "user_text": prompt,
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
        assert mcp_calls[0]["exclude_sweets"] is True, prompt


def test_cross_city_availability_for_dosa_in_delhi_and_thali_in_bengaluru() -> None:
    dosa_cities = find_cities_with_dish("dosa", exclude_city="Delhi")
    assert dosa_cities == ["Bengaluru", "Chennai", "Hyderabad", "Mumbai", "Pune"]

    thali_cities = find_cities_with_dish("thali", exclude_city="Bengaluru")
    assert thali_cities == ["Chennai", "Delhi", "Hyderabad", "Mumbai"]

    class _NoCallMcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            raise AssertionError("Should not search unrelated dishes when city-unavailable")

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            raise AssertionError("Should return deterministic city availability message")

    graph = build_genie_graph(mcp_client=_NoCallMcp(), llm_router=_NoLLM())  # type: ignore[arg-type]
    dosa_state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "dosa",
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
    assert dosa_state["final_reply"] == (
        "Dosa isn't available in Delhi; "
        "it's available in Bengaluru, Chennai, Hyderabad, Mumbai and Pune."
    )

    thali_state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "thali",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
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
    assert thali_state["final_reply"] == (
        "Thali isn't available in Bengaluru; "
        "it's available in Chennai, Delhi, Hyderabad and Mumbai."
    )
