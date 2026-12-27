"""Tests exposing locked_session_allergens and soft_session_allergens in chat API payloads."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.agent.graph import build_genie_graph
from app.core.config import get_settings
from app.db.models import Base
from app.db.session import get_engine
from app.llm.router import LLMResponse
from app.main import app


@pytest.fixture(scope="module")
def split_client(tmp_path_factory: pytest.TempPathFactory):
    db_path: Path = tmp_path_factory.mktemp("splitpayload") / "splitpayload.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()

    engine = get_engine()
    Base.metadata.create_all(bind=engine)

    yield TestClient(app)

    engine.dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def _parse_sse(body: str) -> dict[str, list[dict[str, Any]]]:
    events: dict[str, list[dict[str, Any]]] = {}
    cur_event: str | None = None
    for line in body.splitlines():
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:") and cur_event:
            raw = line.split(":", 1)[1].strip()
            try:
                events.setdefault(cur_event, []).append(json.loads(raw))
            except json.JSONDecodeError:
                pass
    return events


def test_history_done_and_reset_expose_locked_and_soft_split(
    split_client: TestClient,
) -> None:
    email = f"split_{uuid.uuid4().hex[:8]}@test.local"
    r_su = split_client.post("/api/auth/signup", json={"email": email, "password": "Password123!"})
    assert r_su.status_code in (200, 201), r_su.text

    class _FakeMcp:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            return False, {"restaurants": []}

    class _FakeLLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            return LLMResponse(
                content="Okay, noted your preference.",
                tool_calls=[],
                provider="mock",
                model="mock-1",
                input_tokens=10,
                output_tokens=5,
                latency_ms=1,
            )

    def _make_graph(mcp_client: Any, emit: Any = None, **kwargs: Any) -> Any:
        return build_genie_graph(mcp_client=mcp_client, llm_router=_FakeLLM(), emit=emit)  # type: ignore[arg-type]

    with (
        patch("app.api.chat_routes.MCPHttpClient", _FakeMcp),
        patch("app.api.chat_routes.build_genie_graph", _make_graph),
    ):
        # (a) Soft preference: "gluten free options" -> soft=["gluten"], locked=[]
        r1 = split_client.post("/api/chat", json={"message": "gluten free options"})
        assert r1.status_code == 200, r1.text
        done1 = _parse_sse(r1.text)["done"][-1]
        assert done1["soft_session_allergens"] == ["gluten"]
        assert done1["locked_session_allergens"] == []
        assert "gluten" in done1["session_allergens"]

        hj1 = split_client.get("/api/chat/history").json()
        assert hj1["soft_session_allergens"] == ["gluten"]
        assert hj1["locked_session_allergens"] == []
        assert "gluten" in hj1["session_allergens"]

        # (b) Locked allergy: "I'm allergic to gluten" -> locked=["gluten"]
        r2 = split_client.post("/api/chat", json={"message": "I'm allergic to gluten"})
        assert r2.status_code == 200, r2.text
        done2 = _parse_sse(r2.text)["done"][-1]
        assert done2["locked_session_allergens"] == ["gluten"]
        assert "gluten" not in done2["soft_session_allergens"]
        assert "gluten" in done2["session_allergens"]

        hj2 = split_client.get("/api/chat/history").json()
        assert hj2["locked_session_allergens"] == ["gluten"]
        assert "gluten" not in hj2["soft_session_allergens"]

        # (c) Reset clears both lists (and history reflects empty lists)
        rr = split_client.post("/api/chat/reset", json={"clear_cart": True})
        assert rr.status_code == 200, rr.text
        rj = rr.json()
        assert rj["session_allergens"] == []
        assert rj["locked_session_allergens"] == []
        assert rj["soft_session_allergens"] == []

        hj3 = split_client.get("/api/chat/history").json()
        assert hj3["session_allergens"] == []
        assert hj3["locked_session_allergens"] == []
        assert hj3["soft_session_allergens"] == []
