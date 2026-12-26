"""Phase 3 tests: confirmation gate, constraint tightening, 429 fallback, tool safety."""

import asyncio
import os
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from openai import APIStatusError
from sqlalchemy import select

from app.agent.constraints import (
    extract_session_constraints,
    is_strict_affirmative,
    merge_budget_caps,
    needs_clarification,
)
from app.agent.graph import build_genie_graph
from app.agent.mcp_client import MCPHttpClient
from app.core.config import get_settings
from app.db.models import Base, LLMCall
from app.db.session import get_engine, get_session_factory
from app.llm.router import LLMResponse, LLMRouter, ModelSlot


class _FakeMCPClient:
    """In-process fake matching MCPHttpClient interface for deterministic graph tests."""

    def __init__(self) -> None:
        self.called: list[tuple[str, dict[str, Any]]] = []

    async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
        # Mirrors MCPHttpClient.get_safe_tools_for_llm(): place_order is excluded
        return [
            {
                "type": "function",
                "function": {"name": "search_restaurants", "parameters": {"type": "object"}},
            },
            {
                "type": "function",
                "function": {"name": "add_to_cart", "parameters": {"type": "object"}},
            },
            {
                "type": "function",
                "function": {"name": "preview_order", "parameters": {"type": "object"}},
            },
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        self.called.append((name, arguments))
        if name == "place_order":
            return False, {
                "order_id": "ord-123",
                "status": "PLACED",
                "total": 250,
                "eta_minutes": 20,
            }
        if name == "view_cart":
            return False, {"version": 2, "items": [], "total": 0}
        return False, {"ok": True}


class _FakeLLMRouter:
    def __init__(self) -> None:
        self.calls = 0
        self.seen_tools: list[str] = []
        self.seen_messages: list[dict[str, Any]] = []

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        preferred_provider: str | None = None,
        deadline: float | None = None,
    ) -> LLMResponse:
        self.calls += 1
        self.seen_tools = [t["function"]["name"] for t in tools]
        self.seen_messages = messages
        return LLMResponse(
            content="Got it, updating your cart.",
            tool_calls=[],
            provider="gemini",
            model="gemini-3.5-flash-lite",
            input_tokens=50,
            output_tokens=10,
            latency_ms=100,
        )


@pytest.mark.parametrize(
    "text",
    ["yes", "YES!", "confirm", "haan", "place it", "ok", "go ahead", "haan place it"],
)
def test_strict_affirmative_accepts_bare_yes(text: str) -> None:
    assert is_strict_affirmative(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "yes but make it two",
        "yes, add a coke",
        "haan but no peanuts",
        "confirm under 300",
        "no",
        "maybe",
    ],
)
def test_strict_affirmative_rejects_edits(text: str) -> None:
    assert is_strict_affirmative(text) is False


def test_constraint_extraction_and_tighten_only() -> None:
    allergens, cap = extract_session_constraints("no peanuts and without dairy under ₹300")
    assert allergens == ["dairy", "peanut"]
    assert cap == 300
    assert merge_budget_caps(300, 500) == 300  # never relaxes
    assert merge_budget_caps(500, 250) == 250  # tightens
    assert merge_budget_caps(None, 250) == 250


def test_clarification_rules() -> None:
    assert needs_clarification("something nice", cart_is_empty=True) is not None
    assert needs_clarification("make it two", cart_is_empty=True) is not None
    assert needs_clarification("make it two", cart_is_empty=False) is None
    assert needs_clarification("spicy veg biryani under 300", cart_is_empty=True) is None


def test_gate_confirms_yes_and_voids_on_edit() -> None:
    fake_mcp = _FakeMCPClient()
    fake_llm = _FakeLLMRouter()
    graph = build_genie_graph(mcp_client=fake_mcp, llm_router=fake_llm)  # type: ignore[arg-type]

    # Case 1: bare "yes" with pending preview -> place_order directly, 0 LLM calls
    state_yes = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "yes",
                "confirm_pressed": False,
                "pending_preview": {"confirmation_id": "abc123", "total": 250},
                "cart": {"items": [{"name": "Dosa", "quantity": 1, "line_total": 250}]},
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "history": [],
            }
        )
    )
    assert fake_llm.calls == 0
    assert fake_mcp.called[0] == ("place_order", {"confirmation_id": "abc123"})
    assert state_yes["pending_preview"] is None

    # Case 2: "yes but make it two" -> voids preview, never places order, edits qty in code
    fake_mcp.called.clear()
    state_edit = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "yes but make it two",
                "confirm_pressed": False,
                "pending_preview": {"confirmation_id": "abc123", "total": 250},
                "cart": {"items": [{"name": "Dosa", "quantity": 1, "line_total": 250}]},
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": ["peanut"],
                "session_allergens": [],
                "history": [],
            }
        )
    )
    assert all(name != "place_order" for name, _ in fake_mcp.called)
    assert state_edit["pending_preview"] is None
    assert fake_llm.calls == 0
    assert any(
        name == "add_to_cart" and args.get("mode") == "set" and args.get("quantity") == 2
        for name, args in fake_mcp.called
    )
    assert "place_order" not in fake_llm.seen_tools
    # Privacy check: never send email/address/tokens
    joined = " ".join(str(m.get("content", "")) for m in fake_llm.seen_messages)
    assert "secret-token" not in joined


def test_mcp_http_client_strips_place_order_from_llm_tools(monkeypatch) -> None:
    client = MCPHttpClient(base_url="http://localhost:8000", bearer_token="tok")

    async def fake_list() -> list[dict[str, Any]]:
        return [
            {"name": "search_restaurants", "description": "s", "inputSchema": {"type": "object"}},
            {"name": "preview_order", "description": "p", "inputSchema": {"type": "object"}},
            {"name": "place_order", "description": "x", "inputSchema": {"type": "object"}},
        ]

    monkeypatch.setattr(client, "list_tools", fake_list)
    safe = asyncio.run(client.get_safe_tools_for_llm())
    names = [t["function"]["name"] for t in safe]
    assert "place_order" not in names
    assert "search_restaurants" in names
    assert "preview_order" in names


def test_llm_router_fallback_on_429_and_logs_to_db(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "llm.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ["GEMINI_API_KEY"] = "fake-gemini-key"
    os.environ["GROQ_API_KEY"] = "fake-groq-key"
    get_settings.cache_clear()
    get_engine.cache_clear()
    Base.metadata.create_all(bind=get_engine())

    router = LLMRouter(
        chain=[
            ModelSlot(provider="gemini", model="gemini-3.5-flash-lite"),
            ModelSlot(provider="groq", model="openai/gpt-oss-120b"),
        ]
    )

    call_log: list[str] = []

    async def fake_call_slot(slot: ModelSlot, api_key: str, messages: Any, tools: Any):
        call_log.append(slot.key)
        if slot.provider == "gemini":
            req = httpx.Request("POST", "https://example.com/v1/chat/completions")
            resp = httpx.Response(429, headers={"retry-after": "5"}, request=req)
            raise APIStatusError("rate limited", response=resp, body=None)
        return "Hello from Groq fallback!", [], 12, 8

    monkeypatch.setattr(router, "_call_slot", fake_call_slot)
    # Silence unused imports check
    _ = (AsyncMock, MagicMock)

    result = asyncio.run(
        router.complete(
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
        )
    )
    assert result is not None
    assert result.provider == "groq"
    assert call_log == ["gemini:gemini-3.5-flash-lite", "groq:openai/gpt-oss-120b"]
    assert router.breaker.is_open("gemini:gemini-3.5-flash-lite") is True

    with get_session_factory()() as db:
        rows = db.scalars(select(LLMCall)).all()
        assert len(rows) == 2
        assert any(
            r.provider == "gemini" and r.fallback_reason and "429" in r.fallback_reason
            for r in rows
        )
        assert any(r.provider == "groq" and r.input_tokens == 12 for r in rows)

    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def test_llm_router_empty_chain_and_missing_keys_fall_back_to_no_llm(monkeypatch) -> None:
    monkeypatch.setenv("LLM_CHAIN", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    get_settings.cache_clear()

    router = LLMRouter()
    assert router.get_chain() == []
    assert router.get_active_slots() == []
    router.log_active_chain()  # must not raise
    res = asyncio.run(router.complete(messages=[{"role": "user", "content": "hi"}], tools=[]))
    assert res is None
    get_settings.cache_clear()


def test_llm_router_builds_openai_client_without_type_error() -> None:
    router = LLMRouter()
    slot = ModelSlot(provider="gemini", model="gemini-3.5-flash-lite")
    client = router._build_client(slot, "dummy-key")
    assert client is not None


def test_http_400_does_not_open_circuit_breaker(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "llm400.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ["GEMINI_API_KEY"] = "fake-gemini-key"
    os.environ["GROQ_API_KEY"] = "fake-groq-key"
    get_settings.cache_clear()
    get_engine.cache_clear()
    Base.metadata.create_all(bind=get_engine())

    router = LLMRouter(
        chain=[
            ModelSlot(provider="gemini", model="gemini-3.5-flash-lite"),
            ModelSlot(provider="groq", model="openai/gpt-oss-120b"),
        ]
    )

    async def fake_400(slot: ModelSlot, api_key: str, messages: Any, tools: Any):
        if slot.provider == "gemini":
            req = httpx.Request("POST", "https://example.com/v1/chat/completions")
            resp = httpx.Response(400, text='{"error":"bad role sequence"}', request=req)
            raise APIStatusError("bad request", response=resp, body=None)
        return "Groq OK", [], 10, 5

    monkeypatch.setattr(router, "_call_slot", fake_400)
    res = asyncio.run(router.complete(messages=[{"role": "user", "content": "hi"}], tools=[]))
    assert res is not None
    assert res.provider == "groq"
    # 400 MUST NOT open the circuit breaker!
    assert router.breaker.is_open("gemini:gemini-3.5-flash-lite") is False

    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()
