"""SSE chat API routes backed by the LangGraph Genie agent and Postgres persistence."""

import asyncio
import json
import logging
import os
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.graph import build_genie_graph
from app.agent.mcp_client import MCPHttpClient
from app.api.deps import get_current_profile, get_current_user
from app.core.config import get_settings
from app.db.models import CartItem, ChatMessage, ChatSession, Profile, User
from app.db.session import get_db, get_session_factory
from app.services import auth_service, cart_service

router = APIRouter(prefix="/api/chat", tags=["chat"])
logger = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    message: str = Field(default="", max_length=2000)
    confirm: bool = False
    confirmation_id: str | None = None


class ChatResetRequest(BaseModel):
    clear_cart: bool = False


def _check_same_origin(request: Request) -> None:
    """Reject cross-origin browser POSTs on cookie-authenticated write endpoints."""
    origin = request.headers.get("origin")
    if not origin:
        return
    origin_host = (urlparse(origin).hostname or "").lower()
    req_host = (request.url.hostname or "").lower()
    app_host = (urlparse(get_settings().app_base_url).hostname or "").lower()
    allowed = {h for h in (req_host, app_host, "localhost", "127.0.0.1") if h}
    if origin_host not in allowed:
        raise HTTPException(status_code=403, detail="Cross-origin request blocked")


def _get_or_create_session(db: Session, user_id: str) -> ChatSession:
    sess = db.scalar(
        select(ChatSession)
        .where(ChatSession.user_id == user_id)
        .order_by(ChatSession.updated_at.desc())
    )
    if sess is None:
        sess = ChatSession(id=str(uuid.uuid4()), user_id=user_id)
        db.add(sess)
        db.flush()
    return sess


def _load_session_context(
    db: Session,
    session_id: str,
) -> tuple[
    list[dict[str, str]],
    dict[str, Any] | None,
    str | None,
    list[dict[str, Any]],
    int | None,
    list[str],
]:
    msgs = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id)
        .order_by(ChatMessage.created_at.asc())
    ).all()
    history = [
        {"role": m.role, "content": m.content}
        for m in msgs
        if m.role in {"user", "assistant"}
    ]
    pending_preview: dict[str, Any] | None = None
    shown_confirmation_id: str | None = None
    seen_preview = False
    last_options: list[dict[str, Any]] = []
    last_search: dict[str, Any] | None = None
    min_price: int | None = None
    budget_cap: int | None = None
    max_eta_min: int | None = None
    ref_spice: int | None = None
    seen_min_price = False
    seen_budget = False
    seen_eta = False
    seen_ref_spice = False
    session_allergens: list[str] = []
    locked_session_allergens: list[str] = []
    soft_session_allergens: list[str] = []
    pending_replace_dish_id: str | None = None
    seen_locked = False
    seen_soft = False
    seen_replace = False
    for m in reversed(msgs):
        cj = m.constraints_json or {}
        if not cj:
            continue
        if not seen_preview and "pending_preview" in cj:
            pending_preview = cj["pending_preview"]
            shown_confirmation_id = cj.get("shown_confirmation_id")
            seen_preview = True
        if not last_options and cj.get("last_options"):
            last_options = list(cj["last_options"])
        if last_search is None and cj.get("last_search"):
            last_search = dict(cj["last_search"])
        if not seen_min_price and "min_price" in cj:
            min_price = cj["min_price"]
            seen_min_price = True
        if not seen_budget and "budget_cap" in cj:
            budget_cap = cj["budget_cap"]
            seen_budget = True
        if not seen_eta and "max_eta_min" in cj:
            max_eta_min = cj["max_eta_min"]
            seen_eta = True
        if not seen_ref_spice and "ref_spice" in cj:
            ref_spice = cj["ref_spice"]
            seen_ref_spice = True
        if not seen_locked and "locked_session_allergens" in cj:
            locked_session_allergens = list(cj["locked_session_allergens"] or [])
            seen_locked = True
        if not seen_soft and "soft_session_allergens" in cj:
            soft_session_allergens = list(cj["soft_session_allergens"] or [])
            seen_soft = True
        if not seen_replace and "pending_replace_dish_id" in cj:
            pending_replace_dish_id = cj["pending_replace_dish_id"]
            seen_replace = True
        if not session_allergens and cj.get("session_allergens"):
            session_allergens = list(cj["session_allergens"])
    return (
        history,
        pending_preview,
        shown_confirmation_id,
        last_options,
        budget_cap,
        session_allergens,
        max_eta_min,
        last_search,
        min_price,
        ref_spice,
        locked_session_allergens,
        soft_session_allergens,
        pending_replace_dish_id,
    )


@router.get("/history")
def get_chat_history(
    user: User = Depends(get_current_user),
    profile: Profile = Depends(get_current_profile),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sess = _get_or_create_session(db, user.id)
    (
        _,
        _,
        _,
        _,
        persisted_budget_cap,
        persisted_allergens,
        persisted_max_eta,
        _,
        persisted_min_price,
        _,
        persisted_locked_allergens,
        persisted_soft_allergens,
        _,
    ) = _load_session_context(db, sess.id)
    cart_snapshot = cart_service.build_cart_response(
        db, profile, cart_service.get_or_create_cart(db, user.id)
    )
    db.commit()
    msgs = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.session_id == sess.id)
        .order_by(ChatMessage.created_at.asc())
    ).all()
    eff_budget = cart_snapshot.get("budget_cap")
    if eff_budget is None:
        eff_budget = persisted_budget_cap
    eff_allergens = sorted(
        set(cart_snapshot.get("excluded_allergens") or []) | set(persisted_allergens)
    )
    return {
        "session_id": sess.id,
        "session_allergens": eff_allergens,
        "locked_session_allergens": list(persisted_locked_allergens or []),
        "soft_session_allergens": list(persisted_soft_allergens or []),
        "min_price": persisted_min_price,
        "budget_cap": eff_budget,
        "max_eta_min": persisted_max_eta,
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "tool_trace": m.tool_trace,
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
    }


@router.post("/reset")
def reset_chat_session(
    payload: ChatResetRequest,
    request: Request,
    user: User = Depends(get_current_user),
    profile: Profile = Depends(get_current_profile),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Start a fresh chat session and clear temporary session constraints.

    Never modifies profile allergens/diet or placed orders.
    Clears the cart only when clear_cart=True.
    """
    _check_same_origin(request)

    prev = db.scalar(
        select(ChatSession)
        .where(ChatSession.user_id == user.id)
        .order_by(ChatSession.updated_at.desc())
    )
    now = datetime.now(UTC)
    if prev is not None and prev.updated_at is not None:
        prev_ts = (
            prev.updated_at
            if prev.updated_at.tzinfo is not None
            else prev.updated_at.replace(tzinfo=UTC)
        )
        if prev_ts >= now:
            now = prev_ts + timedelta(milliseconds=1)

    new_sess = ChatSession(
        id=str(uuid.uuid4()),
        user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(new_sess)

    cart = cart_service.get_or_create_cart(db, user.id)
    cart.budget_cap = None
    cart.excluded_allergens = []
    if payload.clear_cart:
        items = db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all()
        for it in items:
            db.delete(it)
        cart.restaurant_id = None
    cart.version += 1
    db.commit()
    db.refresh(cart)

    return {
        "session_id": new_sess.id,
        "session_allergens": [],
        "locked_session_allergens": [],
        "soft_session_allergens": [],
        "min_price": None,
        "budget_cap": None,
        "max_eta_min": None,
        "cart": cart_service.build_cart_response(db, profile, cart),
    }


@router.post("")
async def chat_stream(
    payload: ChatRequest,
    request: Request,
    user: User = Depends(get_current_user),
    profile: Profile = Depends(get_current_profile),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """Stream SSE events (token, tool_start, tool_result, cart, preview, error, done)."""
    settings = get_settings()
    # Mint a short-lived server-internal credential per chat turn for loopback /mcp calls.
    # Never reuses the user's visible MCP token or exposes a token to the client/model.
    internal_token = auth_service.create_internal_mcp_token(db, user.id)

    sess = _get_or_create_session(db, user.id)
    (
        history,
        pending_preview,
        shown_confirmation_id,
        last_options,
        persisted_budget_cap,
        persisted_allergens,
        persisted_max_eta,
        persisted_last_search,
        persisted_min_price,
        persisted_ref_spice,
        persisted_locked_allergens,
        persisted_soft_allergens,
        persisted_replace_dish_id,
    ) = _load_session_context(db, sess.id)
    cart_snapshot = cart_service.view_cart(db, profile)

    # Persist user message immediately
    user_text = payload.message.strip() or ("confirm" if payload.confirm else "")
    db.add(
        ChatMessage(
            id=str(uuid.uuid4()),
            session_id=sess.id,
            user_id=user.id,
            role="user",
            content=user_text,
        )
    )
    db.commit()

    # Use loopback http://127.0.0.1:$PORT when deployed so internal MCP calls skip the public edge
    port = os.environ.get("PORT")
    if port:
        base_url = f"http://127.0.0.1:{port}"
    elif request.url.hostname in {"localhost", "127.0.0.1"}:
        base_url = f"{request.url.scheme}://{request.url.netloc}"
    else:
        base_url = settings.app_base_url.rstrip("/")

    mcp_client = MCPHttpClient(base_url=base_url, bearer_token=internal_token)
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    async def emit(event: str, data: dict[str, Any]) -> None:
        await queue.put((event, data))

    compiled = build_genie_graph(mcp_client=mcp_client, emit=emit)

    effective_budget_cap = cart_snapshot.get("budget_cap")
    if effective_budget_cap is None:
        effective_budget_cap = persisted_budget_cap
    effective_allergens = sorted(
        set(cart_snapshot.get("excluded_allergens") or []) | set(persisted_allergens)
    )

    initial_state: dict[str, Any] = {
        "user_text": user_text,
        "confirm_pressed": payload.confirm,
        "history": history,
        # Privacy invariant: never send email, address, or tokens to any LLM
        "diet": profile.diet,
        "profile_allergens": list(profile.allergens or []),
        "city": profile.city,
        "default_budget": profile.default_budget,
        "session_allergens": effective_allergens,
        "locked_session_allergens": persisted_locked_allergens,
        "soft_session_allergens": persisted_soft_allergens,
        "pending_replace_dish_id": persisted_replace_dish_id,
        "min_price": persisted_min_price,
        "budget_cap": effective_budget_cap,
        "max_eta_min": persisted_max_eta,
        "cart": cart_snapshot,
        "pending_preview": pending_preview,
        "shown_confirmation_id": shown_confirmation_id,
        "requested_confirmation_id": payload.confirmation_id,
        "last_options": last_options,
        "last_search": persisted_last_search,
        "ref_spice": persisted_ref_spice,
        "tool_trace": [],
    }

    async def run_agent() -> None:
        hallucinated_entities = 0
        hallucinated_violations: list[str] = []
        models_used: list[str] = []
        no_llm_mode = False
        out_session_allergens = list(effective_allergens)
        out_locked_allergens = list(persisted_locked_allergens or [])
        out_soft_allergens = list(persisted_soft_allergens or [])
        out_min_price = persisted_min_price
        out_budget_cap = effective_budget_cap
        out_max_eta = persisted_max_eta
        model_ms = 0
        tool_ms = 0
        retry_ms = 0
        try:
            final_state = await compiled.ainvoke(initial_state)
            hallucinated_entities = int(final_state.get("hallucinated_entities", 0))
            hallucinated_violations = list(final_state.get("hallucinated_violations") or [])
            models_used = list(final_state.get("models_used") or [])
            no_llm_mode = bool(final_state.get("no_llm_mode", False))
            out_session_allergens = list(final_state.get("session_allergens") or [])
            out_locked_allergens = list(final_state.get("locked_session_allergens") or [])
            out_soft_allergens = list(final_state.get("soft_session_allergens") or [])
            out_min_price = final_state.get("min_price")
            out_budget_cap = final_state.get("budget_cap")
            out_max_eta = final_state.get("max_eta_min")
            model_ms = int(final_state.get("model_ms", 0))
            tool_ms = int(final_state.get("tool_ms", 0))
            retry_ms = int(final_state.get("retry_ms", 0))
            with get_session_factory()() as persist_db:
                # Sync replaceable session budget cap back to the cart row so add_to_cart
                # immediately honors raised or cleared caps (allergens stay tighten-only).
                p_cart = cart_service.get_or_create_cart(persist_db, user.id)
                new_bcap = final_state.get("budget_cap")
                if p_cart.budget_cap != new_bcap:
                    p_cart.budget_cap = new_bcap
                persist_db.add(
                    ChatMessage(
                        id=str(uuid.uuid4()),
                        session_id=sess.id,
                        user_id=user.id,
                        role="assistant",
                        content=final_state.get("final_reply", ""),
                        tool_trace=final_state.get("tool_trace") or None,
                        constraints_json={
                            "pending_preview": final_state.get("pending_preview"),
                            "shown_confirmation_id": final_state.get("shown_confirmation_id")
                            or (
                                (final_state.get("pending_preview") or {}).get("confirmation_id")
                            ),
                            "last_options": final_state.get("last_options") or [],
                            "last_search": final_state.get("last_search"),
                            "session_allergens": final_state.get("session_allergens") or [],
                            "locked_session_allergens": final_state.get(
                                "locked_session_allergens"
                            )
                            or [],
                            "soft_session_allergens": final_state.get("soft_session_allergens")
                            or [],
                            "pending_replace_dish_id": final_state.get("pending_replace_dish_id"),
                            "min_price": final_state.get("min_price"),
                            "budget_cap": final_state.get("budget_cap"),
                            "max_eta_min": final_state.get("max_eta_min"),
                            "ref_spice": final_state.get("ref_spice"),
                            "hallucinated_entities": hallucinated_entities,
                            "hallucinated_violations": hallucinated_violations,
                        },
                    )
                )
                persist_db.commit()
        except Exception as exc:  # noqa: BLE001
            # Log full traceback server-side (never includes keys, tokens, or addresses)
            logger.exception("Agent execution failed: %s", type(exc).__name__)
            await queue.put(
                (
                    "error",
                    {
                        "code": "AGENT_ERROR",
                        "message": f"Something went wrong ({type(exc).__name__}).",
                        "hint": "Please try again or use the filter form.",
                    },
                )
            )
        finally:
            await queue.put(
                (
                    "done",
                    {
                        "session_id": sess.id,
                        "hallucinated_entities": hallucinated_entities,
                        "hallucinated_violations": hallucinated_violations,
                        "models_used": models_used,
                        "no_llm_mode": no_llm_mode,
                        "session_allergens": out_session_allergens,
                        "locked_session_allergens": out_locked_allergens,
                        "soft_session_allergens": out_soft_allergens,
                        "min_price": out_min_price,
                        "budget_cap": out_budget_cap,
                        "max_eta_min": out_max_eta,
                        "model_ms": model_ms,
                        "tool_ms": tool_ms,
                        "retry_ms": retry_ms,
                    },
                )
            )
            await queue.put(None)
            # Revoke the short-lived internal token right after the turn completes
            try:
                auth_service.revoke_token(db, internal_token)
            except Exception:  # noqa: BLE001
                pass

    async def event_stream() -> AsyncGenerator[str, None]:
        task = asyncio.create_task(run_agent())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                ev, data = item
                yield f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        finally:
            await task

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
