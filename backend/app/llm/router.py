"""6-level OpenAI-compatible LLM router with circuit breaker and DB call logging.

Chain order comes from LLM_CHAIN env var (never hard-coded):
  1. gemini:gemini-3.5-flash-lite
  2. gemini:gemini-3.1-flash-lite
  3. groq:openai/gpt-oss-120b
  4. groq:qwen/qwen3.8-27b
  5. openrouter:<free-model>
  6. no-LLM mode (returns None so the agent falls back to structured UI controls)
"""

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

from app.core.config import get_settings
from app.db.models import LLMCall
from app.db.session import get_session_factory

logger = logging.getLogger(__name__)

PROVIDER_BASE_URLS: dict[str, str] = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}
CIRCUIT_BREAKER_SECONDS = 60.0
REQUEST_TIMEOUT_SECONDS = 20.0
TURN_BUDGET_SECONDS = 35.0
MAX_RETRY_AFTER_SECONDS = 5.0


@dataclass(frozen=True)
class ModelSlot:
    provider: str
    model: str

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass
class ToolCallSpec:
    id: str
    name: str
    arguments: dict[str, Any]
    extra_content: dict[str, Any] | None = None


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[ToolCallSpec]
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    fallback_reason: str | None = None


def parse_llm_chain(chain_str: str) -> list[ModelSlot]:
    """Parse comma-separated 'provider:model' entries from LLM_CHAIN env var."""
    slots: list[ModelSlot] = []
    for raw in chain_str.split(","):
        item = raw.strip()
        if not item or ":" not in item:
            continue
        provider, model = item.split(":", 1)
        p = provider.strip().lower()
        m = model.strip()
        if p in PROVIDER_BASE_URLS and m:
            slots.append(ModelSlot(provider=p, model=m))
    return slots


def _get_api_key(provider: str) -> str:
    settings = get_settings()
    if provider == "gemini":
        return settings.gemini_api_key.strip()
    if provider == "groq":
        return settings.groq_api_key.strip()
    if provider == "openrouter":
        return settings.openrouter_api_key.strip()
    return ""


class CircuitBreaker:
    """In-memory per-model circuit breaker (60s open window on failure)."""

    def __init__(self, cooldown_seconds: float = CIRCUIT_BREAKER_SECONDS) -> None:
        self.cooldown_seconds = cooldown_seconds
        self._open_until: dict[str, float] = {}

    def is_open(self, model_key: str) -> bool:
        until = self._open_until.get(model_key, 0.0)
        if until <= time.monotonic():
            self._open_until.pop(model_key, None)
            return False
        return True

    def trip(self, model_key: str, retry_after_seconds: float | None = None) -> None:
        delay = self.cooldown_seconds
        if retry_after_seconds is not None and retry_after_seconds > 0:
            delay = min(max(retry_after_seconds, 1.0), MAX_RETRY_AFTER_SECONDS)
        self._open_until[model_key] = time.monotonic() + delay


def _log_llm_call(
    *,
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    latency_ms: int,
    fallback_reason: str | None,
) -> None:
    try:
        with get_session_factory()() as db:
            db.add(
                LLMCall(
                    id=str(uuid.uuid4()),
                    provider=provider,
                    model=model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    fallback_reason=fallback_reason[:250] if fallback_reason else None,
                )
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to log llm_call: %s", type(exc).__name__)


def _adapt_messages_for_provider(
    provider: str,
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Convert tool-call messages lacking Gemini thought_signature to plain text for Gemini."""
    if provider != "gemini":
        return messages
    needs_flatten = False
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            for tc in m["tool_calls"]:
                if not tc.get("extra_content"):
                    needs_flatten = True
                    break
    if not needs_flatten:
        return messages
    out: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            names = [tc.get("function", {}).get("name", "tool") for tc in m["tool_calls"]]
            out.append({"role": "assistant", "content": f"(called tools: {', '.join(names)})"})
        elif role == "tool":
            out.append({"role": "user", "content": f"[tool result] {m.get('content', '')}"})
        else:
            out.append(m)
    return out
def _parse_retry_after(exc: APIStatusError) -> float | None:
    try:
        raw = exc.response.headers.get("retry-after")
        if raw is not None:
            return float(raw)
    except Exception:  # noqa: BLE001
        pass
    return None


def _log_rate_limit_headers(provider: str, model: str, headers: Any) -> None:
    interesting = {
        k: v
        for k, v in dict(headers or {}).items()
        if "ratelimit" in k.lower() or "retry-after" in k.lower()
    }
    if interesting:
        logger.info("Rate limit headers for %s:%s -> %s", provider, model, interesting)


class LLMRouter:
    """Routes chat-with-tools requests across the configured fallback chain."""

    def __init__(self, chain: list[ModelSlot] | None = None) -> None:
        self._explicit_chain = chain
        self.breaker = CircuitBreaker()
        self._logged_headers: set[str] = set()

    def get_chain(self) -> list[ModelSlot]:
        if self._explicit_chain is not None:
            return list(self._explicit_chain)
        return parse_llm_chain(get_settings().llm_chain)

    def get_active_slots(self) -> list[ModelSlot]:
        """Return configured chain slots that have a non-empty API key set."""
        return [s for s in self.get_chain() if _get_api_key(s.provider)]

    def log_active_chain(self) -> None:
        """Log which LLM chain levels are active at startup (names only, never keys)."""
        chain = self.get_chain()
        if not chain:
            logger.warning("LLM_CHAIN is empty; running in no-LLM mode.")
            return
        active = [s.key for s in chain if _get_api_key(s.provider)]
        skipped = [s.key for s in chain if not _get_api_key(s.provider)]
        if active:
            logger.info("Active LLM chain (%d): %s", len(active), ", ".join(active))
        else:
            logger.warning("No LLM API keys configured; running in no-LLM mode.")
        if skipped:
            logger.info("Skipped unconfigured LLM slots: %s", ", ".join(skipped))

    def _ordered_slots(self, preferred_provider: str | None) -> list[ModelSlot]:
        chain = self.get_chain()
        if not preferred_provider:
            return chain
        same = [s for s in chain if s.provider == preferred_provider]
        other = [s for s in chain if s.provider != preferred_provider]
        return same + other

    def _build_client(self, slot: ModelSlot, api_key: str) -> AsyncOpenAI:
        """Construct the OpenAI-compatible client (float timeout works with httpx2)."""
        return AsyncOpenAI(
            api_key=api_key,
            base_url=PROVIDER_BASE_URLS[slot.provider],
            timeout=float(REQUEST_TIMEOUT_SECONDS),
            max_retries=0,
        )

    async def _call_slot(
        self,
        slot: ModelSlot,
        api_key: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> tuple[str, list[ToolCallSpec], int, int]:
        client = self._build_client(slot, api_key)
        raw_resp = await client.chat.completions.with_raw_response.create(
            model=slot.model,
            messages=messages,  # type: ignore[arg-type]
            tools=tools if tools else None,  # type: ignore[arg-type]
            tool_choice="auto" if tools else None,
            temperature=0.2,
        )
        if slot.key not in self._logged_headers:
            _log_rate_limit_headers(slot.provider, slot.model, raw_resp.headers)
            self._logged_headers.add(slot.key)

        completion = raw_resp.parse()
        choice = completion.choices[0].message
        content = choice.content or ""
        usage = completion.usage
        in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
        out_tok = int(getattr(usage, "completion_tokens", 0) or 0)

        parsed_calls: list[ToolCallSpec] = []
        for tc in choice.tool_calls or []:
            args = json.loads(tc.function.arguments or "{}")
            if not isinstance(args, dict):
                raise ValueError("Tool arguments must be a JSON object")
            extra = getattr(tc, "extra_content", None)
            if extra is None and hasattr(tc, "model_extra") and tc.model_extra:
                extra = tc.model_extra.get("extra_content")
            parsed_calls.append(
                ToolCallSpec(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=args,
                    extra_content=extra if isinstance(extra, dict) else None,
                )
            )
        return content, parsed_calls, in_tok, out_tok

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        preferred_provider: str | None = None,
        deadline: float | None = None,
    ) -> LLMResponse | None:
        """Try each available model in order; return None if budget spent or no-LLM mode."""
        chain = self._ordered_slots(preferred_provider)
        if not chain:
            return None

        effective_deadline = (
            deadline if deadline is not None else (time.monotonic() + TURN_BUDGET_SECONDS)
        )
        last_reason: str | None = None

        for slot in chain:
            remaining = effective_deadline - time.monotonic()
            if remaining <= 0:
                last_reason = "turn_budget_exhausted"
                logger.warning(
                    "Turn LLM budget exhausted (%.1fs); returning fallback",
                    TURN_BUDGET_SECONDS,
                )
                return None

            api_key = _get_api_key(slot.provider)
            if not api_key:
                last_reason = f"missing_key:{slot.provider}"
                continue
            if self.breaker.is_open(slot.key):
                last_reason = f"circuit_open:{slot.key}"
                continue

            # Allow one retry on invalid tool JSON arguments per slot
            for attempt in range(2):
                remaining = effective_deadline - time.monotonic()
                if remaining <= 0:
                    last_reason = "turn_budget_exhausted"
                    return None
                per_call_timeout = min(REQUEST_TIMEOUT_SECONDS, max(0.05, remaining))
                start = time.perf_counter()
                try:
                    adapted_msgs = _adapt_messages_for_provider(slot.provider, messages)
                    content, tool_calls, in_tok, out_tok = await asyncio.wait_for(
                        self._call_slot(slot, api_key, adapted_msgs, tools),
                        timeout=per_call_timeout,
                    )
                    latency_ms = int((time.perf_counter() - start) * 1000)
                    _log_llm_call(
                        provider=slot.provider,
                        model=slot.model,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        latency_ms=latency_ms,
                        fallback_reason=last_reason,
                    )
                    return LLMResponse(
                        content=content,
                        tool_calls=tool_calls,
                        provider=slot.provider,
                        model=slot.model,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        latency_ms=latency_ms,
                        fallback_reason=last_reason,
                    )
                except (json.JSONDecodeError, ValueError) as exc:
                    latency_ms = int((time.perf_counter() - start) * 1000)
                    last_reason = f"invalid_tool_args:{slot.key}"
                    _log_llm_call(
                        provider=slot.provider,
                        model=slot.model,
                        input_tokens=0,
                        output_tokens=0,
                        latency_ms=latency_ms,
                        fallback_reason=last_reason,
                    )
                    logger.warning(
                        "LLM slot %s failed (%s, %dms): %s",
                        slot.key,
                        last_reason,
                        latency_ms,
                        type(exc).__name__,
                    )
                    if attempt == 0:
                        continue
                    self.breaker.trip(slot.key)
                    break
                except APIStatusError as exc:
                    latency_ms = int((time.perf_counter() - start) * 1000)
                    code = exc.status_code
                    retry_after = _parse_retry_after(exc)
                    last_reason = f"http_{code}:{slot.key}"
                    if code == 400:
                        body_preview = ""
                        try:
                            body_preview = (exc.response.text or "")[:180].replace("\n", " ")
                        except Exception:  # noqa: BLE001
                            body_preview = str(exc)[:140]
                        last_reason = f"http_400:{slot.key}:{body_preview}"
                        logger.warning(
                            "LLM slot %s HTTP 400 (%dms): body=%s",
                            slot.key,
                            latency_ms,
                            body_preview,
                        )
                    else:
                        logger.warning(
                            "LLM slot %s failed (%s, %dms)",
                            slot.key,
                            last_reason,
                            latency_ms,
                        )
                    _log_llm_call(
                        provider=slot.provider,
                        model=slot.model,
                        input_tokens=0,
                        output_tokens=0,
                        latency_ms=latency_ms,
                        fallback_reason=last_reason,
                    )
                    # Only 429 and 5xx open the circuit breaker; 400 is a request-shape issue.
                    if code == 429 or code >= 500:
                        self.breaker.trip(slot.key, retry_after_seconds=retry_after)
                    break
                except (
                    APITimeoutError,
                    APIConnectionError,
                    httpx.TimeoutException,
                    TimeoutError,
                ) as exc:
                    latency_ms = int((time.perf_counter() - start) * 1000)
                    last_reason = f"timeout_or_conn:{slot.key}:{type(exc).__name__}"
                    logger.warning(
                        "LLM slot %s failed (%s, %dms)",
                        slot.key,
                        last_reason,
                        latency_ms,
                    )
                    _log_llm_call(
                        provider=slot.provider,
                        model=slot.model,
                        input_tokens=0,
                        output_tokens=0,
                        latency_ms=latency_ms,
                        fallback_reason=last_reason,
                    )
                    self.breaker.trip(slot.key)
                    break

        return None


_default_router = LLMRouter()


def get_llm_router() -> LLMRouter:
    return _default_router
