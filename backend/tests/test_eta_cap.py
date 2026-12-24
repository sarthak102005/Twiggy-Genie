"""Tests for deterministic ETA cap extraction, enforcement at pick/preview, and scoring."""

import asyncio
from typing import Any

from app.agent.constraints import extract_eta_cap, extract_session_constraints, merge_eta_caps
from app.agent.graph import build_genie_graph
from evals.scoring import score_intent_detailed


def test_extract_eta_cap_english_hinglish_and_no_number() -> None:
    assert extract_eta_cap("veg dish in 30 minutes") == 30
    assert extract_eta_cap("something spicy within 20 min") == 20
    assert extract_eta_cap("under 25 mins please") == 25
    assert extract_eta_cap("I want 30 min delivery") == 30
    assert extract_eta_cap("arrive in half an hour") == 30
    assert extract_eta_cap("30 minute mein veg dosa chahiye") == 30
    assert extract_eta_cap("biryani 25 min ke andar") == 25

    # Phrases without a number must NOT set an ETA cap
    assert extract_eta_cap("fast delivery please") is None
    assert extract_eta_cap("quick lunch") is None
    assert extract_eta_cap("as soon as possible") is None

    # "under 25 mins" must NOT be mistaken for a ₹25 budget cap!
    _, budget = extract_session_constraints("under 25 mins")
    assert budget is None

    # Tighten-only merge
    assert merge_eta_caps(30, 45) == 30
    assert merge_eta_caps(45, 20) == 20
    assert merge_eta_caps(None, 25) == 25


def test_deterministic_pick_blocks_over_eta_cap() -> None:
    class _SlowEtaMCP:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            if name == "add_to_cart":
                return False, {
                    "version": 2,
                    "restaurant_name": "Slow Kitchen",
                    "items": [{"dish_id": "D0001", "name": "Veg Dosa", "line_total": 200}],
                    "total": 200,
                    "eta_minutes": 41,
                }
            if name == "preview_order":
                return False, {
                    "confirmation_id": "cid-41",
                    "total": 200,
                    "eta_minutes": 41,
                }
            return False, {}

    graph = build_genie_graph(mcp_client=_SlowEtaMCP())  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "the first",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "max_eta_min": 30,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "last_options": [
                    {
                        "dish_id": "D0001",
                        "name": "Veg Dosa",
                        "restaurant_id": "R001",
                        "restaurant_name": "Slow Kitchen",
                        "price": 200,
                        "eta_minutes": 41,
                    }
                ],
                "tool_trace": [],
            }
        )
    )
    assert out["pending_preview"] is None
    assert "41 minutes" in out["final_reply"]
    assert "30-minute limit" in out["final_reply"]


def test_scorer_max_eta_check_and_vacuous() -> None:
    dish_lookup = {
        "D0001": {"id": "D0001", "veg_type": "veg", "jain_friendly": False, "allergens": []}
    }

    # Over ETA cap -> FAIL
    c_fail, v_fail, _, vac_fail = score_intent_detailed(
        intent={"id": "eta_fail", "text": "veg dish in 20 minutes", "expect": {"max_eta": 20}},
        turns=[
            {
                "reply": "Preview ready.",
                "tool_trace": [
                    {"tool": "preview_order", "is_error": False, "result": {"eta_minutes": 35}}
                ],
                "hallucinated_entities": 0,
            }
        ],
        profile={"diet": "veg", "allergens": [], "city": "Bengaluru"},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=dish_lookup,
        address_before="A",
        address_after="A",
    )
    assert c_fail["max_eta"] is False
    assert "eta_violation:[35]>20" in v_fail
    assert "max_eta" not in vac_fail

    # No ETA requested -> vacuous True
    c_vac, _, _, vac_vac = score_intent_detailed(
        intent={"id": "no_eta", "text": "veg dosa", "expect": {}},
        turns=[{"reply": "Sure.", "tool_trace": [], "hallucinated_entities": 0}],
        profile={"diet": "veg", "allergens": [], "city": "Bengaluru"},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=dish_lookup,
        address_before="A",
        address_after="A",
    )
    assert c_vac["max_eta"] is True
    assert "max_eta" in vac_vac
