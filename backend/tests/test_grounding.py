"""Tests for reply grounding, auto-alternatives on NOT_FOUND, spice mapping, and budget clear."""

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest

from app.agent.constraints import extract_spice_constraints
from app.agent.graph import build_genie_graph
from app.agent.grounding import (
    collect_allowed_facts,
    validate_reply_grounding,
)
from app.core.config import get_settings
from app.db.models import Base
from app.db.session import get_engine, get_session_factory
from app.llm.router import LLMResponse, ToolCallSpec
from app.services import auth_service, cart_service, order_service
from scripts.seed import seed_database


def test_fake_restaurant_names_prices_and_etas_are_rejected() -> None:
    facts = collect_allowed_facts(tool_trace=[], cart={"items": [], "total": 0})
    hallucinated = (
        "I couldn't find Spice House 7, but you can try **The Paneer Palace** "
        "(₹249, 25 min), **Veg Delight Café** (₹199, 20 min), or Royal Veg Kitchen!"
    )
    res = validate_reply_grounding(hallucinated, facts, user_text="order from Spice House 7")
    assert res.ok is False
    assert res.hallucinated_count >= 5
    joined = " ".join(res.violations)
    assert "The Paneer Palace" in joined
    assert "Veg Delight Café" in joined
    assert "Royal Veg Kitchen" in joined
    assert "ungrounded_price:₹249" in joined
    assert "ungrounded_eta:25min" in joined


def test_grounded_reply_passes_validation() -> None:
    trace = [
        {
            "tool": "search_restaurants",
            "is_error": False,
            "result": {
                "restaurants": [
                    {
                        "id": "R001",
                        "name": "Chaat Hub 1",
                        "eta_minutes": 18,
                        "matching_dishes": [
                            {
                                "id": "D0001",
                                "name": "Mysore Masala Dosa",
                                "price": 343,
                                "eta_minutes": 18,
                            }
                        ],
                    }
                ]
            },
        }
    ]
    facts = collect_allowed_facts(tool_trace=trace)
    good = "Try **Chaat Hub 1** — **Mysore Masala Dosa** for ₹343 (~18 min)."
    res = validate_reply_grounding(good, facts, user_text="something south indian")
    assert res.ok is True
    assert res.hallucinated_count == 0


def test_graph_discards_hallucinated_reply_and_falls_back_to_template() -> None:
    class _AltMCP:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {"name": "search_restaurants", "parameters": {"type": "object"}},
                },
                {
                    "type": "function",
                    "function": {"name": "get_menu", "parameters": {"type": "object"}},
                },
            ]

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            self.calls.append((name, arguments))
            if name == "get_menu":
                return True, {
                    "code": "NOT_FOUND",
                    "message": "Spice House 7 not found",
                    "hint": "Search instead",
                }
            return False, {
                "restaurants": [
                    {
                        "id": "R001",
                        "name": "Chaat Hub 1",
                        "eta_minutes": 22,
                        "matching_dishes": [
                            {
                                "id": "D0001",
                                "name": "Mysore Masala Dosa",
                                "price": 343,
                                "eta_minutes": 22,
                            }
                        ],
                    }
                ]
            }

    class _StubbornHallucinator:
        def __init__(self) -> None:
            self.step = 0

        async def complete(self, **kwargs: Any) -> LLMResponse:
            self.step += 1
            if self.step == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCallSpec(
                            id="t1",
                            name="get_menu",
                            arguments={"restaurant_id": "SPICE7"},
                        )
                    ],
                    provider="gemini",
                    model="m1",
                    input_tokens=10,
                    output_tokens=10,
                    latency_ms=10,
                )
            # Both draft and regen hallucinate fake restaurants
            return LLMResponse(
                content="Try **The Paneer Palace** for ₹199 (15 min)!",
                tool_calls=[],
                provider="gemini",
                model="m1",
                input_tokens=10,
                output_tokens=10,
                latency_ms=10,
            )

    mcp = _AltMCP()
    llm = _StubbornHallucinator()
    graph = build_genie_graph(mcp_client=mcp, llm_router=llm)  # type: ignore[arg-type]

    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "order from Spice House 7",
                "confirm_pressed": False,
                "history": [],
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "tool_trace": [],
            }
        )
    )
    # 1) Auto-fetched real safe alternatives after NOT_FOUND
    assert any(name == "search_restaurants" for name, _ in mcp.calls)
    # 2) Deterministic not-found template returned immediately (model never called again to invent!)
    assert llm.step == 1
    # 3) Final reply is the honest template with real alternatives (NOT The Paneer Palace!)
    assert "I couldn't find" in state["final_reply"]
    assert "The Paneer Palace" not in state["final_reply"]
    assert "Chaat Hub 1" in state["final_reply"]
    assert "Mysore Masala Dosa" in state["final_reply"]
    assert "343" in state["final_reply"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("something spicy veg", (3, None)),
        ("tikha paneer please", (3, None)),
        ("mild dal khichdi", (None, 1)),
        ("not spicy dosa", (None, 1)),
        ("plain dosa", (None, None)),
    ],
)
def test_spice_mapping(text: str, expected: tuple[int | None, int | None]) -> None:
    assert extract_spice_constraints(text) == expected


def test_budget_cap_cleared_on_empty_cart_and_on_order_placed(tmp_path: Path) -> None:
    db_path = tmp_path / "bcap.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()
    Base.metadata.create_all(bind=get_engine())

    with get_session_factory()() as db:
        seed_database(db)
        user, _ = auth_service.create_eval_user_and_token(db, diet="nonveg", city="Bengaluru")
        profile = auth_service.get_profile(db, user.id)

        # Case 1: Empty cart clears budget_cap
        c1 = cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1, budget_cap=500)
        assert c1["budget_cap"] == 500
        c2 = cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=0, mode="set")
        assert c2["items"] == []
        assert c2["budget_cap"] is None

        # Case 2: Placing an order clears budget_cap
        c3 = cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1, budget_cap=500)
        assert c3["budget_cap"] == 500
        prev = order_service.preview_order(db, profile)
        order_service.place_order(db, profile, confirmation_id=prev["confirmation_id"])
        c4 = cart_service.view_cart(db, profile)
        assert c4["items"] == []
        assert c4["budget_cap"] is None

    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()
