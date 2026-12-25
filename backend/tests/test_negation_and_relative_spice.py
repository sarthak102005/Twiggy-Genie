"""Tests for turn-level dish negation, relative spice, and reply/card consistency guard."""

from __future__ import annotations

import asyncio
from typing import Any

from app.agent.constraints import extract_relative_spice, extract_spice_constraints
from app.agent.entity_resolver import extract_excluded_terms, extract_hard_terms
from app.agent.graph import build_genie_graph
from app.agent.grounding import collect_allowed_facts, validate_reply_grounding
from app.llm.router import LLMResponse, ToolCallSpec


def test_negation_phrases_excluded_and_never_requested() -> None:
    for text, expected_excl in [
        ("same spice level other than dosa", "dosa"),
        ("no dosa, something spicy", "dosa"),
        ("veg dish except paneer", "paneer"),
        ("dosa ke alawa kuch", "dosa"),
        ("paneer nahi chahiye", "paneer"),
        ("dosa ko chhod ke kuch", "dosa"),
    ]:
        excl = extract_excluded_terms(text)
        assert expected_excl in excl, (text, excl)
        hard = [t.value.lower() for t in extract_hard_terms(text)]
        assert all(expected_excl not in h for h in hard), (text, hard)


def test_mildly_spicy_and_relative_spice_parsing() -> None:
    assert extract_spice_constraints("mildly spicy dish") == (2, 3)
    assert extract_spice_constraints("slightly spicy") == (2, 3)
    assert extract_spice_constraints("medium spicy") == (2, 3)

    assert extract_relative_spice("same spice level other than dosa") == "same"
    assert extract_relative_spice("more spicy") == "more"
    assert extract_relative_spice("thoda aur teekha") == "more"
    assert extract_relative_spice("less spicy") == "less"


def test_same_spice_level_without_reference_asks_one_question() -> None:
    class _NoMcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            raise AssertionError("Should clarify before searching")

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            raise AssertionError("Should clarify deterministically")

    graph = build_genie_graph(mcp_client=_NoMcp(), llm_router=_NoLLM())  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "same spice level",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "ref_spice": None,
                "tool_trace": [],
            }
        )
    )
    assert "?" in out["final_reply"]
    assert "spice level" in out["final_reply"].lower()


def test_three_turn_flow_and_card_reply_consistency() -> None:
    search_args: list[dict[str, Any]] = []
    emitted_opts: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted_opts.append(list(data.get("options") or []))

    all_rests = [
        {
            "id": "R010",
            "name": "Dosa Hub 10",
            "cuisine": "South Indian",
            "is_open": True,
            "eta_minutes": 22,
            "matching_dishes": [
                {
                    "id": "D101",
                    "name": "Masala Dosa",
                    "price": 180,
                    "spice_level": 3,
                    "eta_minutes": 22,
                    "allergens": [],
                },
                {
                    "id": "D102",
                    "name": "Mysore Masala Dosa",
                    "price": 210,
                    "spice_level": 4,
                    "eta_minutes": 22,
                    "allergens": [],
                },
            ],
        },
        {
            "id": "R073",
            "name": "Tadka Cafe 73",
            "cuisine": "North Indian",
            "is_open": True,
            "eta_minutes": 26,
            "matching_dishes": [
                {
                    "id": "D731",
                    "name": "Kadai Paneer",
                    "price": 272,
                    "spice_level": 4,
                    "eta_minutes": 26,
                    "allergens": ["dairy"],
                }
            ],
        },
        {
            "id": "R097",
            "name": "Dosa Junction 97",
            "cuisine": "North Indian",
            "is_open": True,
            "eta_minutes": 24,
            "matching_dishes": [
                {
                    "id": "D971",
                    "name": "Chole Bhature",
                    "price": 220,
                    "spice_level": 4,
                    "eta_minutes": 24,
                    "allergens": ["gluten"],
                }
            ],
        },
    ]

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {"name": "search_restaurants", "parameters": {"type": "object"}},
                }
            ]

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            search_args.append(dict(args))
            min_sp = args.get("min_spice")
            max_sp = args.get("max_spice")
            q = str(args.get("query") or "").lower()
            out_r = []
            for r in all_rests:
                ds = [
                    d
                    for d in r["matching_dishes"]
                    if (not q or q in d["name"].lower())
                    and (min_sp is None or d["spice_level"] >= int(min_sp))
                    and (max_sp is None or d["spice_level"] <= int(max_sp))
                ]
                if ds:
                    out_r.append({**r, "matching_dishes": ds})
            return False, {"restaurants": out_r}

    def _make_llm(reply_text: str) -> Any:
        class _L:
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
                    content=reply_text,
                    tool_calls=[],
                    provider="mock",
                    model="mock-1",
                    input_tokens=20,
                    output_tokens=10,
                    latency_ms=1,
                )

        return _L()

    mcp = _Mcp()

    # Turn 1: "mildly spicy dish" -> min_spice=2, max_spice=3
    g1 = build_genie_graph(
        mcp_client=mcp,  # type: ignore[arg-type]
        llm_router=_make_llm("Here is Masala Dosa (₹180)."),
        emit=emit,
    )
    s1 = asyncio.run(
        g1.ainvoke(
            {
                "user_text": "mildly spicy dish",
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
    assert search_args[-1]["min_spice"] == 2
    assert search_args[-1]["max_spice"] == 3
    assert s1["ref_spice"] == 3

    # Turn 2: "more spicy" -> min_spice=4 (ref_spice 3 + 1)
    g2 = build_genie_graph(
        mcp_client=mcp,
        llm_router=_make_llm("Try Mysore Masala Dosa (₹210)."),
        emit=emit,
    )
    s2 = asyncio.run(
        g2.ainvoke(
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
                "last_options": s1["last_options"],
                "ref_spice": s1["ref_spice"],
                "tool_trace": [],
            }
        )
    )
    assert search_args[-1]["min_spice"] == 4
    assert s2["ref_spice"] == 4

    # Turn 3: "same spice level other than dosa" -> min_spice=4, max_spice=4, NO query="dosa"!
    emitted_opts.clear()
    g3 = build_genie_graph(
        mcp_client=mcp,
        llm_router=_make_llm(
            "Tadka Cafe 73 offers Kadai Paneer and Dosa Junction 97 has Chole Bhature."
        ),
        emit=emit,
    )
    s3 = asyncio.run(
        g3.ainvoke(
            {
                "user_text": "same spice level other than dosa",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": s2["last_options"],
                "ref_spice": s2["ref_spice"],
                "tool_trace": [],
            }
        )
    )
    assert "query" not in search_args[-1]
    assert search_args[-1]["min_spice"] == 4
    assert search_args[-1]["max_spice"] == 4
    assert len(emitted_opts) >= 1
    final_cards = s3["last_options"]
    assert all("dosa" not in o["name"].lower() for o in final_cards)
    assert {o["name"] for o in final_cards} == {"Kadai Paneer", "Chole Bhature"}


def test_never_shown_dish_still_flagged_by_grounding() -> None:
    facts = collect_allowed_facts(
        tool_trace=[],
        last_options=[
            {
                "dish_id": "D731",
                "name": "Kadai Paneer",
                "restaurant_name": "Tadka Cafe 73",
                "price": 272,
            }
        ],
    )
    res = validate_reply_grounding(
        "You should try **Ghost Pepper Biryani** from **Fake Kitchen** for ₹999.", facts
    )
    assert not res.ok
    assert any("999" in v for v in res.violations)
