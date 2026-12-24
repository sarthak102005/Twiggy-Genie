"""Tests for deterministic dish-term prefetch, card locking, and category grounding."""

import asyncio
from typing import Any

from app.agent.entity_resolver import extract_hard_terms, find_missing_hard_terms
from app.agent.graph import build_genie_graph
from app.agent.grounding import AllowedFacts, validate_reply_grounding
from app.llm.router import LLMResponse, ToolCallSpec


def test_hard_terms_and_prefetch_for_one_word_and_phrase_queries() -> None:
    cases = [
        ("thali", "Mumbai", "veg", [], "dish", "thali"),
        ("thali near me", "Hyderabad", "veg", [], "dish", "thali"),
        ("dosa", "Bengaluru", "veg", [], "dish", "dosa"),
        ("paneer tikka", "Hyderabad", "veg", [], "dish", "paneer tikka"),
        ("biryani", "Hyderabad", "nonveg", [], "dish", "biryani"),
    ]
    for text, city, diet, allergens, exp_kind, exp_val in cases:
        terms = extract_hard_terms(text)
        assert len(terms) >= 1, text
        assert terms[0].kind == exp_kind, (text, terms)
        assert exp_val.lower() in terms[0].value.lower(), (text, terms)
        assert find_missing_hard_terms(text, city=city, diet=diet, allergens=allergens) == [], text

    # Term with no safe match -> goes to not_found_node instead of prefetch
    missing = find_missing_hard_terms(
        "paneer biryani", city="Pune", diet="veg", allergens=[]
    )
    assert len(missing) == 1
    assert missing[0].reason == "not_in_catalog"


def test_prefetch_locks_thali_cards_against_model_cuisine_drift() -> None:
    mcp_calls: list[dict[str, Any]] = []
    emitted_options: list[list[dict[str, Any]]] = []

    async def _emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted_options.append(list(data.get("options") or []))

    class _ThaliMCP:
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
            mcp_calls.append(arguments)
            if arguments.get("query") == "thali":
                return False, {
                    "restaurants": [
                        {
                            "id": "R010",
                            "name": "South Spice 10",
                            "cuisine": "South Indian",
                            "eta_minutes": 25,
                            "matching_dishes": [
                                {
                                    "id": "D0250",
                                    "name": "Veg Thali (Regular)",
                                    "price": 280,
                                    "spice_level": 2,
                                    "eta_minutes": 25,
                                    "allergens": ["dairy"],
                                }
                            ],
                        }
                    ]
                }
            # Model tries to drift with cuisine="North Indian" and no query!
            return False, {
                "restaurants": [
                    {
                        "id": "R002",
                        "name": "Tandoor Hub 2",
                        "cuisine": "North Indian",
                        "eta_minutes": 30,
                        "matching_dishes": [
                            {
                                "id": "D0031",
                                "name": "Aloo Paratha",
                                "price": 199,
                                "spice_level": 1,
                                "eta_minutes": 30,
                                "allergens": ["gluten"],
                            }
                        ],
                    }
                ]
            }

    class _DriftingLLM:
        def __init__(self) -> None:
            self.step = 0

        async def complete(self, **kwargs: Any) -> LLMResponse:
            self.step += 1
            if self.step == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCallSpec(
                            id="s-bad",
                            name="search_restaurants",
                            arguments={"cuisine": "North Indian"},
                        )
                    ],
                    provider="gemini",
                    model="gemini-3.5-flash-lite",
                    input_tokens=50,
                    output_tokens=10,
                    latency_ms=10,
                )
            return LLMResponse(
                content="Here is Veg Thali (Regular) from South Spice 10 for ₹280.",
                tool_calls=[],
                provider="gemini",
                model="gemini-3.5-flash-lite",
                input_tokens=50,
                output_tokens=10,
                latency_ms=10,
            )

    graph = build_genie_graph(
        mcp_client=_ThaliMCP(),  # type: ignore[arg-type]
        llm_router=_DriftingLLM(),  # type: ignore[arg-type]
        emit=_emit,
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "thali",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Mumbai",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    # 1. Agent prefetched query="thali" BEFORE the model ran
    assert mcp_calls[0].get("query") == "thali"
    # 2. Option cards stayed locked to Veg Thali even after model's cuisine="North Indian" call
    assert len(emitted_options) == 1
    assert emitted_options[0][0]["dish_id"] == "D0250"
    assert out["last_options"][0]["name"] == "Veg Thali (Regular)"


def test_category_grounding_rejects_ungrounded_thali_claim() -> None:
    facts = AllowedFacts(
        restaurants={"tandoor hub 2"},
        dishes={"aloo paratha", "kadai paneer", "dal makhani"},
        cuisines={"north indian"},
        prices={199, 249, 272},
        etas={25},
        has_any_results=True,
    )
    res = validate_reply_grounding(
        "Here are some veg North Indian thalis: Aloo Paratha, Kadai Paneer, and Dal Makhani.",
        facts,
        user_text="thali",
    )
    assert res.ok is False
    assert "ungrounded_category:thali" in res.violations

    # Negated mention is allowed
    neg = validate_reply_grounding(
        "I couldn't find any thali options, only Aloo Paratha and Dal Makhani.",
        facts,
        user_text="thali",
    )
    assert "ungrounded_category:thali" not in neg.violations
