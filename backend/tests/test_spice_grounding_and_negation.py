"""Tests for apart-from negation, focus-based relative spice, and spice grounding."""

from __future__ import annotations

import asyncio
from typing import Any

from app.agent.constraints import clamp_spice, extract_relative_spice
from app.agent.entity_resolver import extract_excluded_terms, extract_hard_terms
from app.agent.graph import build_genie_graph
from app.agent.grounding import (
    build_grounded_template_reply,
    collect_allowed_facts,
    validate_reply_grounding,
)
from app.llm.router import LLMResponse, ToolCallSpec


def test_apart_from_and_other_negations_excluded() -> None:
    for text, term in [
        ("Options apart from dosa?", "dosa"),
        ("options other than dosa", "dosa"),
        ("no dosa", "dosa"),
        ("besides paneer, what else?", "paneer"),
        ("dosa ke alawa kuch", "dosa"),
        ("dosa ko chhod ke", "dosa"),
    ]:
        assert term in extract_excluded_terms(text), text
        hard = [t.value.lower() for t in extract_hard_terms(text)]
        assert all(term not in h for h in hard), (text, hard)


def test_same_level_isi_level_pay_and_clamp() -> None:
    assert extract_relative_spice("same level") == "same"
    assert extract_relative_spice("isi level pay north indian options bataao") == "same"
    assert extract_relative_spice("same level pe north indian") == "same"
    assert extract_relative_spice("same spice") == "same"
    assert clamp_spice(6) == 5
    assert clamp_spice(-1) == 0


def test_repeated_more_spicy_uses_focus_dish_and_clamps() -> None:
    seen_args: list[dict[str, Any]] = []

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {"name": "search_restaurants", "parameters": {"type": "object"}},
                }
            ]

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            seen_args.append(dict(args))
            return False, {
                "restaurants": [
                    {
                        "id": "R010",
                        "name": "Spice Kitchen",
                        "cuisine": "North Indian",
                        "is_open": True,
                        "eta_minutes": 25,
                        "matching_dishes": [
                            {
                                "id": "D1",
                                "name": "Paneer Tikka",
                                "price": 280,
                                "spice_level": 4,
                                "eta_minutes": 25,
                                "allergens": ["dairy"],
                            }
                        ],
                    }
                ]
            }

    class _LLM:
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
                content="Here is Paneer Tikka from Spice Kitchen (₹280).",
                tool_calls=[],
                provider="mock",
                model="mock-1",
                input_tokens=20,
                output_tokens=10,
                latency_ms=1,
            )

    mcp = _Mcp()
    # Focus dish is spice 3 -> "more spicy" asks for min_spice=4 (NOT 5!)
    g1 = build_genie_graph(mcp_client=mcp, llm_router=_LLM())  # type: ignore[arg-type]
    s1 = asyncio.run(
        g1.ainvoke(
            {
                "user_text": "more spicy",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [
                    {
                        "dish_id": "D0",
                        "name": "Masala Dosa",
                        "restaurant_name": "Dosa Hub",
                        "price": 180,
                        "spice_level": 3,
                    }
                ],
                "ref_spice": 5,  # stale filter must NOT override focus dish (spice 3)
                "tool_trace": [],
            }
        )
    )
    assert seen_args[-1]["min_spice"] == 4
    assert s1["ref_spice"] == 4

    # Focus dish already at spice 4 -> "same level" asks for exact 4
    g2 = build_genie_graph(mcp_client=mcp, llm_router=_LLM())  # type: ignore[arg-type]
    asyncio.run(
        g2.ainvoke(
            {
                "user_text": "isi level pay options bataao",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": s1["last_options"],
                "ref_spice": s1["ref_spice"],
                "tool_trace": [],
            }
        )
    )
    assert seen_args[-1]["min_spice"] == 4
    assert seen_args[-1]["max_spice"] == 4


def test_filter_hiding_all_matches_names_itself_and_closest_levels() -> None:
    class _NorthIndianMcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            # Nothing at exact spice 4, only 3 and 5 exist
            if args.get("min_spice") == 4 and args.get("max_spice") == 4:
                return False, {"restaurants": []}
            return False, {
                "restaurants": [
                    {
                        "id": "R073",
                        "name": "Tadka Cafe 73",
                        "cuisine": "North Indian",
                        "is_open": True,
                        "eta_minutes": 25,
                        "matching_dishes": [
                            {
                                "id": "D1",
                                "name": "Kadai Paneer",
                                "price": 272,
                                "spice_level": 3,
                                "eta_minutes": 25,
                                "allergens": ["dairy"],
                            },
                            {
                                "id": "D2",
                                "name": "Chilli Paneer",
                                "price": 290,
                                "spice_level": 5,
                                "eta_minutes": 25,
                                "allergens": ["dairy"],
                            },
                        ],
                    }
                ]
            }

    class _NeverLLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            raise AssertionError("Should return deterministic closest-level explanation")

    graph = build_genie_graph(mcp_client=_NorthIndianMcp(), llm_router=_NeverLLM())  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "same level north indian",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [
                    {
                        "dish_id": "D0",
                        "name": "Mysore Dosa",
                        "restaurant_name": "Dosa Hub",
                        "price": 200,
                        "spice_level": 4,
                    }
                ],
                "ref_spice": 4,
                "tool_trace": [],
            }
        )
    )
    reply = out["final_reply"]
    assert "no north indian dishes at spice 4" in reply.lower()
    assert "3 and 5" in reply
    assert "drop the spice filter" in reply.lower()


def test_spice_adjective_grounding_rewrites_wrong_label_to_numeric() -> None:
    tool_trace = [
        {
            "tool": "search_restaurants",
            "is_error": False,
            "result": {
                "restaurants": [
                    {
                        "id": "R045",
                        "name": "Chaat Corner 45",
                        "cuisine": "Street Food",
                        "eta_minutes": 20,
                        "matching_dishes": [
                            {
                                "id": "D451",
                                "name": "Pav Bhaji",
                                "price": 180,
                                "spice_level": 2,
                                "eta_minutes": 20,
                            }
                        ],
                    }
                ]
            },
        }
    ]
    facts = collect_allowed_facts(tool_trace=tool_trace)

    bad = validate_reply_grounding("Try this spicy Pav Bhaji from Chaat Corner 45 (₹180).", facts)
    assert not bad.ok
    assert any(v.startswith("ungrounded_spice:pav bhaji:spicy:actual_2") for v in bad.violations)

    # Template reply states numeric level explicitly
    tmpl = build_grounded_template_reply(facts)
    assert "spice 2/5" in tmpl

    # Accurate label passes
    ok_med = validate_reply_grounding(
        "Try this medium spicy Pav Bhaji from Chaat Corner 45 (₹180).", facts
    )
    assert ok_med.ok, ok_med.violations

    # Calling 2/5 dish "mild" fails (mild requires <= 1)
    bad_mild = validate_reply_grounding(
        "Try this mild Pav Bhaji from Chaat Corner 45 (₹180).", facts
    )
    assert not bad_mild.ok
    assert any(
        v.startswith("ungrounded_spice:pav bhaji:mild:actual_2") for v in bad_mild.violations
    )
