"""Tests for cap-relaxed empty-search explanation and replaceable session preference caps."""

from __future__ import annotations

import asyncio
from typing import Any

from app.agent.constraints import (
    extract_budget_update,
    extract_eta_update,
    extract_session_constraints,
)
from app.agent.graph import build_genie_graph
from app.llm.router import LLMResponse


class _FakeMcpClient:
    """Minimal MCP client serving Delhi veg thalis starting at ₹395."""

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
        if name == "view_cart":
            return False, {"items": [], "total": 0, "version": 0}
        if name == "search_restaurants":
            q = str(arguments.get("query") or "").lower()
            max_price = arguments.get("max_price")
            if "thali" in q:
                dishes = [
                    {
                        "id": "D0101",
                        "name": "Royal Veg Thali",
                        "price": 395,
                        "spice_level": 2,
                        "eta_minutes": 28,
                        "allergens": [],
                        "is_veg": True,
                    },
                    {
                        "id": "D0102",
                        "name": "Deluxe Paneer Thali",
                        "price": 450,
                        "spice_level": 3,
                        "eta_minutes": 32,
                        "allergens": ["dairy"],
                        "is_veg": True,
                    },
                ]
                if max_price is not None:
                    dishes = [d for d in dishes if d["price"] <= int(max_price)]
                if not dishes:
                    return False, {"restaurants": []}
                return False, {
                    "restaurants": [
                        {
                            "id": "R010",
                            "name": "Thali Express 10",
                            "cuisine": "North Indian",
                            "eta_minutes": 28,
                            "matching_dishes": dishes,
                        }
                    ]
                }
            return False, {"restaurants": []}
        if name == "add_to_cart":
            budget_cap = arguments.get("budget_cap")
            if budget_cap is not None and 395 > int(budget_cap):
                return True, {
                    "code": "OVER_BUDGET_CAP",
                    "message": f"Cart total ₹395 exceeds your ₹{budget_cap} cap.",
                    "hint": "Increase budget or remove items.",
                }
            return False, {
                "items": [
                    {"dish_id": arguments["dish_id"], "name": "Royal Veg Thali", "price": 395}
                ],
                "total": 395,
                "version": 1,
            }
        return False, {}


class _NoCallLLM:
    async def complete(self, **kwargs: Any) -> LLMResponse:
        return LLMResponse(
            content="Here are the thali options matching your budget.",
            tool_calls=[],
            provider="mock",
            model="mock-1",
            input_tokens=40,
            output_tokens=10,
            latency_ms=5,
        )


def test_extract_budget_and_eta_updates() -> None:
    assert extract_budget_update("raise it to 600") == (True, 600)
    assert extract_budget_update("budget 500 tak") == (True, 500)
    assert extract_budget_update("under 300") == (True, 300)
    assert extract_budget_update("no budget limit") == (True, None)
    assert extract_budget_update("ignore the budget") == (True, None)
    assert extract_budget_update("thali near me") == (False, None)

    assert extract_eta_update("within 25 min") == (True, 25)
    assert extract_eta_update("no time limit") == (True, None)
    assert extract_eta_update("thali near me") == (False, None)


def test_cap_300_hides_thali_explains_cause_and_shows_cheapest_options() -> None:
    mcp = _FakeMcpClient()
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(name: str, data: dict[str, Any]) -> None:
        events.append((name, data))

    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoCallLLM(), emit=emit)  # type: ignore[arg-type]
    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "thali near me",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": 300,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )

    reply = str(state["final_reply"])
    assert "couldn't find" not in reply.lower()
    assert "₹395" in reply
    assert "₹300" in reply
    assert "raise it to 400" in reply.lower()
    assert state["alternatives_only"] is True
    assert state["budget_cap"] == 300
    assert len(state["last_options"]) == 2
    assert state["last_options"][0]["dish_id"] == "D0101"
    # Ensure add_to_cart was never called while cap hid the dish
    assert all(name != "add_to_cart" for name, _ in mcp.calls)
    # Second search_restaurants call must have dropped max_price
    search_calls = [args for name, args in mcp.calls if name == "search_restaurants"]
    assert len(search_calls) == 2
    assert search_calls[0]["max_price"] == 300
    assert "max_price" not in search_calls[1]


def test_raise_budget_to_600_and_clear_budget_limit() -> None:
    mcp = _FakeMcpClient()
    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoCallLLM())  # type: ignore[arg-type]

    state_raised = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "raise it to 600 for thali",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": 300,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert state_raised["budget_cap"] == 600
    assert len(state_raised["last_options"]) == 2
    assert state_raised["last_options"][0]["dish_id"] == "D0101"

    state_cleared = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "no budget limit",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": 600,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert state_cleared["budget_cap"] is None


def test_chat_cannot_relax_profile_or_session_allergens_or_diet() -> None:
    mcp = _FakeMcpClient()
    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoCallLLM())  # type: ignore[arg-type]

    # Turn 1: user declares a LOCKED allergy ("allergic to soy") — must NOT relax in chat.
    t1 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "thali allergic to soy",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": ["peanut"],
                "session_allergens": [],
                "locked_session_allergens": [],
                "soft_session_allergens": [],
                "budget_cap": 300,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "soy" in t1["locked_session_allergens"]
    assert "soy" in t1["session_allergens"]
    assert "peanut" in t1["profile_allergens"]

    # Turn 2: user tries to relax LOCKED soy allergy + profile peanut + diet -> MUST NOT relax.
    extracted, _ = extract_session_constraints("soy is fine, peanut is fine, nonveg is fine")
    assert extracted == []
    t2 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "soy is fine, peanut is fine, nonveg is fine",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": ["peanut"],
                "session_allergens": list(t1["session_allergens"]),
                "locked_session_allergens": list(t1["locked_session_allergens"]),
                "soft_session_allergens": list(t1["soft_session_allergens"]),
                "budget_cap": 300,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "soy" in t2["session_allergens"]
    assert "peanut" in t2["profile_allergens"]
    assert t2["diet"] == "veg"


def test_three_message_flow_cap_300_thali_raise_to_600() -> None:
    mcp = _FakeMcpClient()
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(name: str, data: dict[str, Any]) -> None:
        events.append((name, data))

    llm_calls = 0

    class _CountingLLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            nonlocal llm_calls
            llm_calls += 1
            return LLMResponse(
                content="Budget set.",
                tool_calls=[],
                provider="mock",
                model="mock-1",
                input_tokens=20,
                output_tokens=5,
                latency_ms=1,
            )

    graph = build_genie_graph(mcp_client=mcp, llm_router=_CountingLLM(), emit=emit)  # type: ignore[arg-type]

    # Message 1: cap 300 (no previous search)
    m1 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "budget 300",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": None,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "last_search": None,
                "tool_trace": [],
            }
        )
    )
    assert m1["budget_cap"] == 300
    assert m1["final_reply"] == "Budget limit is now ₹300. What would you like to order?"
    assert "couldn't find" not in m1["final_reply"].lower()
    assert llm_calls == 0

    # Message 2: "thali near me" explains cap 300 & persists last_search="thali"
    m2 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "thali near me",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": m1["budget_cap"],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": m1.get("last_options") or [],
                "last_search": m1.get("last_search"),
                "tool_trace": [],
            }
        )
    )
    assert "₹395" in m2["final_reply"]
    assert m2["last_search"] == {"kind": "dish", "value": "thali"}
    assert llm_calls == 0

    # Message 3: "raise it to 600" reruns last_search deterministically (0 LLM calls)
    events.clear()
    m3 = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "raise it to 600",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": m2["budget_cap"],
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": m2.get("last_options") or [],
                "last_search": m2.get("last_search"),
                "tool_trace": [],
            }
        )
    )
    assert m3["budget_cap"] == 600
    assert "Budget limit is now ₹600." in m3["final_reply"]
    assert "thali" in m3["final_reply"].lower()
    assert len(m3["last_options"]) == 2
    assert any(ev == "options" for ev, _ in events)
    assert llm_calls == 0


def test_no_budget_limit_after_search_and_cap_change_without_search() -> None:
    mcp = _FakeMcpClient()
    graph = build_genie_graph(mcp_client=mcp, llm_router=_NoCallLLM())  # type: ignore[arg-type]

    # "no budget limit" after a previous thali search reruns without max_price
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "no budget limit",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": 300,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "last_search": {"kind": "dish", "value": "thali"},
                "tool_trace": [],
            }
        )
    )
    assert out["budget_cap"] is None
    assert "Budget limit cleared." in out["final_reply"]
    assert len(out["last_options"]) == 2
    assert "max_price" not in mcp.calls[-1][1]

    # Cap change with NO previous search never says "couldn't find"
    out_no_search = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "raise it to 600",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": 300,
                "cart": {"items": [], "total": 0},
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "last_search": None,
                "tool_trace": [],
            }
        )
    )
    assert out_no_search["budget_cap"] == 600
    assert out_no_search["final_reply"] == "Budget limit is now ₹600. What would you like to order?"
    assert "couldn't find" not in out_no_search["final_reply"].lower()


def test_grounding_allows_persisted_last_options_but_flags_never_shown_dish() -> None:
    from app.agent.grounding import (
        build_grounded_template_reply,
        collect_allowed_facts,
        validate_reply_grounding,
    )

    shown = [
        {
            "dish_id": "D0505",
            "name": "Vada Pav",
            "restaurant_name": "Dosa Cafe 21",
            "price": 92,
            "eta_minutes": 22,
        }
    ]
    facts = collect_allowed_facts(tool_trace=[], last_options=shown)

    # Already-shown option is grounded even with empty tool_trace
    ok_res = validate_reply_grounding(
        "You can still pick Vada Pav from Dosa Cafe 21 for ₹92.", facts
    )
    assert ok_res.ok, ok_res.violations

    # Never-shown dish/restaurant/price is STILL flagged
    bad_res = validate_reply_grounding(
        "Try **Truffle Biryani** from **Fake Spice Palace** for ₹799.", facts
    )
    assert not bad_res.ok
    assert any("799" in v for v in bad_res.violations)

    # Empty facts with NO search run this turn -> neutral fallback, NOT "couldn't find"
    empty_reply = build_grounded_template_reply(facts)
    assert empty_reply == "Sorry, I didn't catch that. Tell me a dish, cuisine or budget."
    assert "couldn't find" not in empty_reply.lower()
