"""Tests for confirmation binding to shown preview, CART_CHANGED auto-refresh, and plain copy."""

import asyncio
import os
from pathlib import Path
from typing import Any

from app.agent.graph import build_genie_graph
from app.core.config import get_settings
from app.core.errors import customer_message_for_code
from app.db.models import Base
from app.db.session import get_engine, get_session_factory
from app.services import auth_service, cart_service, order_service
from scripts.seed import seed_database


def test_customer_error_messages_hide_tool_names() -> None:
    msg = customer_message_for_code("CART_CHANGED", "Call preview_order again.")
    assert "preview_order" not in msg
    assert "cart changed" in msg.lower()


def test_two_session_cart_changed_auto_refreshes_preview_and_matches_total(
    tmp_path: Path,
) -> None:
    """Preview -> change cart elsewhere -> confirm rejected -> fresh preview -> confirm matches."""
    db_path = tmp_path / "twosess.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()
    Base.metadata.create_all(bind=get_engine())

    with get_session_factory()() as db:
        seed_database(db)
        user, _ = auth_service.create_eval_user_and_token(db, diet="nonveg", city="Bengaluru")
        profile = auth_service.get_profile(db, user.id)

        # Session 1: add D0001 qty=1 and preview
        cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1)
        prev1 = order_service.preview_order(db, profile)
        cid1 = prev1["confirmation_id"]

        # Session 2: change cart elsewhere (qty=2)
        c_new = cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=2, mode="set")
        new_total = c_new["total"]

        # Bridge MCPHttpClient directly to the service layer on this DB
        class _SvcMCP:
            async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
                return []

            async def call_tool(
                self, name: str, arguments: dict[str, Any]
            ) -> tuple[bool, dict[str, Any]]:
                from app.core.errors import TwiggyError

                try:
                    if name == "view_cart":
                        return False, cart_service.view_cart(db, profile)
                    if name == "preview_order":
                        return False, order_service.preview_order(db, profile)
                    if name == "place_order":
                        return False, order_service.place_order(
                            db,
                            profile,
                            confirmation_id=str(arguments["confirmation_id"]),
                        )
                    return True, {"code": "INVALID_INPUT", "message": "unknown"}
                except TwiggyError as exc:
                    return True, exc.to_payload()

        events: list[tuple[str, dict[str, Any]]] = []

        async def emit(ev: str, data: dict[str, Any]) -> None:
            events.append((ev, data))

        graph = build_genie_graph(mcp_client=_SvcMCP(), emit=emit)  # type: ignore[arg-type]

        # Confirm with stale cid1 -> rejected, plain message, NO tool name, fresh preview emitted
        s1 = asyncio.run(
            graph.ainvoke(
                {
                    "user_text": "",
                    "confirm_pressed": True,
                    "requested_confirmation_id": cid1,
                    "pending_preview": prev1,
                    "shown_confirmation_id": cid1,
                    "cart": c_new,
                    "diet": profile.diet,
                    "city": profile.city,
                    "profile_allergens": [],
                    "session_allergens": [],
                    "history": [],
                }
            )
        )
        assert "preview_order" not in s1["final_reply"]
        assert "cart changed" in s1["final_reply"].lower()
        assert s1["pending_preview"]["total"] == new_total
        assert s1["pending_preview"]["confirmation_id"] != cid1
        assert any(ev == "preview" and d["total"] == new_total for ev, d in events)

        # Confirm again with the NEW displayed confirmation_id -> placed total equals displayed
        cid2 = s1["pending_preview"]["confirmation_id"]
        s2 = asyncio.run(
            graph.ainvoke(
                {
                    "user_text": "",
                    "confirm_pressed": True,
                    "requested_confirmation_id": cid2,
                    "pending_preview": s1["pending_preview"],
                    "shown_confirmation_id": cid2,
                    "cart": s1["cart"],
                    "diet": profile.diet,
                    "city": profile.city,
                    "profile_allergens": [],
                    "session_allergens": [],
                    "history": [],
                }
            )
        )
        assert "Order placed!" in s2["final_reply"]
        assert f"₹{new_total}" in s2["final_reply"]

    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def test_typed_yes_after_unseen_preview_refresh_does_not_place() -> None:
    called: list[str] = []

    class _SpyMCP:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(
            self, name: str, arguments: dict[str, Any]
        ) -> tuple[bool, dict[str, Any]]:
            called.append(name)
            return False, {}

    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        events.append((ev, data))

    graph = build_genie_graph(mcp_client=_SpyMCP(), emit=emit)  # type: ignore[arg-type]

    state = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "yes",
                "confirm_pressed": False,
                "pending_preview": {"confirmation_id": "new-cid", "total": 600, "eta_minutes": 25},
                "shown_confirmation_id": "old-cid",
                "cart": {"items": [{"name": "Dosa", "quantity": 2, "line_total": 600}]},
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "history": [],
            }
        )
    )
    assert "place_order" not in called
    assert state["shown_confirmation_id"] == "new-cid"
    assert any(ev == "preview" and d["confirmation_id"] == "new-cid" for ev, d in events)
    assert "review and confirm again" in state["final_reply"].lower()
