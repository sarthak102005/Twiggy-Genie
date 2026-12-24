"""Tests for the 35s per-turn LLM wall-clock budget and 5s retry-after cap."""

import asyncio
import time
from typing import Any

import httpx
from openai import APIStatusError

from app.agent.graph import build_genie_graph
from app.llm import router as router_mod
from app.llm.router import MAX_RETRY_AFTER_SECONDS, CircuitBreaker, LLMRouter, ModelSlot


def test_circuit_breaker_caps_retry_after_at_5_seconds() -> None:
    cb = CircuitBreaker(cooldown_seconds=60.0)
    cb.trip("gemini:m1", retry_after_seconds=120.0)
    assert cb.is_open("gemini:m1") is True
    remaining = cb._open_until["gemini:m1"] - time.monotonic()
    assert 0 < remaining <= MAX_RETRY_AFTER_SECONDS + 0.1


def test_router_respects_turn_budget_on_slow_and_503_providers(monkeypatch) -> None:
    monkeypatch.setattr(router_mod, "_get_api_key", lambda provider: "fake-key")
    monkeypatch.setattr(router_mod, "_log_llm_call", lambda **kwargs: None)

    slots = [
        ModelSlot(provider="gemini", model="slow-1"),
        ModelSlot(provider="gemini", model="err-503"),
        ModelSlot(provider="groq", model="slow-2"),
    ]
    r = LLMRouter(chain=slots)
    called: list[str] = []

    async def _fake_call_slot(
        slot: ModelSlot, api_key: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> tuple[str, list[Any], int, int]:
        called.append(slot.key)
        if slot.model == "err-503":
            req = httpx.Request("POST", "https://example.com/v1/chat/completions")
            resp = httpx.Response(503, headers={"retry-after": "120"}, request=req)
            raise APIStatusError("Service unavailable", response=resp, body=None)
        await asyncio.sleep(5.0)
        return "too late", [], 1, 1

    monkeypatch.setattr(r, "_call_slot", _fake_call_slot)

    budget_sec = 0.25
    t0 = time.perf_counter()
    res = asyncio.run(
        r.complete(
            messages=[{"role": "user", "content": "hi"}],
            tools=[],
            deadline=time.monotonic() + budget_sec,
        )
    )
    elapsed = time.perf_counter() - t0
    assert res is None
    assert elapsed < 1.0  # Finished promptly under the budget, never waited 5s or 120s!


def test_router_skips_open_circuit_with_zero_wait(monkeypatch) -> None:
    monkeypatch.setattr(router_mod, "_get_api_key", lambda provider: "fake-key")
    monkeypatch.setattr(router_mod, "_log_llm_call", lambda **kwargs: None)

    slot = ModelSlot(provider="gemini", model="tripped")
    r = LLMRouter(chain=[slot])
    r.breaker.trip(slot.key, retry_after_seconds=60.0)

    t0 = time.perf_counter()
    res = asyncio.run(r.complete(messages=[{"role": "user", "content": "hi"}], tools=[]))
    assert res is None
    assert (time.perf_counter() - t0) < 0.1


def test_graph_reports_slow_assistant_when_turn_budget_spent() -> None:
    class _EmptyMCP:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            return False, {}

    class _SlowLLM:
        async def complete(self, **kwargs: Any) -> None:
            return None

    graph = build_genie_graph(
        mcp_client=_EmptyMCP(),  # type: ignore[arg-type]
        llm_router=_SlowLLM(),  # type: ignore[arg-type]
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "veg dinner under 300",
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
                "turn_deadline": time.monotonic() - 1.0,
            }
        )
    )
    # entry_router sets a fresh deadline, so verify graph handles None cleanly
    assert out["no_llm_mode"] is True
    assert (
        "temporarily unavailable" in out["final_reply"].lower()
        or "slow" in out["final_reply"].lower()
    )
