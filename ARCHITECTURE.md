# Twiggy Genie — Architecture

> **Central principle:** The LLM proposes; deterministic Python code and Postgres transactions decide.

## System Overview

One Python FastAPI service on **Render** (free, Singapore) connected to **Neon Postgres** (free, Singapore):

```text
External MCP client (Inspector / Cursor / Claude Desktop)
        │  Streamable HTTP + Bearer token
        ▼
  ┌──────────────────────────────────────────────────────────┐
  │                 FastAPI Single Origin                    │
  │                                                          │
  │  /mcp  ──► MCPServer (mcp==2.4.0, 8 typed tools)        │
  │              │                                           │
  │  /api  ──► Thin REST routes (auth, profile, cart,        │
  │            orders, SSE tracking, /api/chat, /eval/token) │
  │              │                                           │
  │  /     ──► Built React SPA (web/dist, Vite + TS + TW)   │
  │                                                          │
  │  Genie Agent (LangGraph) ──loopback HTTP──► /mcp         │
  │    • entry_router (deterministic gate, 0 LLM calls)      │
  │    • place_order_gate (NO LLM, binds shown_cid)          │
  │    • pick_option_node (deterministic, real dish_id)      │
  │    • clear_cart_node (deterministic, no-LLM safe)        │
  │    • clarify_node (1 question on vague/no-referent)      │
  │    • agent_llm (7 safe tools; place_order stripped)      │
  │    • execute_tools (allergen/budget/spice + grounding)   │
  └──────────────────────┬───────────────────────────────────┘
                         │
              ┌──────────┴──────────┐
              ▼                     ▼
     Service Layer + policy.py   LLM Router (OpenAI-compat)
     • Pure, fail-closed enums   1. gemini-3.5-flash-lite
     • Atomic confirmation tx    2. gemini-3.1-flash-lite
     • On-read ETA-scaled sim    3. groq openai/gpt-oss-120b
     • description_raw hidden    4. groq qwen/qwen3.8-27b
              │                  5. openrouter/free
              ▼                  6. no-LLM filter form mode
        Neon Postgres
```

## Key Safety Guarantees

1. **Prompt injection defence (data layer):** Restaurant `description` text (including the 8 altered rows: `R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) is stored only in `description_raw` and never returned by any REST endpoint, MCP tool, or LLM prompt.
2. **Allergens, diet, budget, hours (`policy.py`):** Closed enums (`Diet`, `Allergen`) fail closed. Session constraints only tighten; chat can never relax a profile allergen or diet. `is_open == false` always blocks; `open_hours` (with overnight wrap) is gated by `ENFORCE_OPEN_HOURS`.
3. **Confirmation protocol (`order_service.py`):**
   - `preview_order` rejects totals > ₹2,000 without `acknowledge_high_value=True` (`HIGH_VALUE_ACK_REQUIRED`, no ID).
   - Otherwise issues a 128-bit random ID (only SHA-256 hash stored), valid 5 minutes, single use, bound to `user_id`, `cart.version`, `address_snapshot`, and `total`.
   - `place_order` consumes it with one atomic conditional `UPDATE ... WHERE used_at IS NULL AND expires_at > now()` inside the order transaction. Parallel calls create exactly one order (verified on Neon Postgres).
4. **LLM confirmation gate (`agent/graph.py`):** The model is **never** given `place_order`. Only `place_order_gate` calls it after a Confirm button press (with matching `confirmation_id`) or a strict bare affirmative matching `shown_confirmation_id`. Anything extra (e.g. `"yes but make it two"`) voids the preview.
5. **Grounding & ID integrity (`agent/grounding.py`, `agent/options.py`):**
   - `options` SSE events come directly from structured `search_restaurants` results (up to 5).
   - Invented `dish_id`s are blocked with `INVALID_DISH_ID` before reaching `/mcp/`.
   - Hallucinated names, prices, or ETAs trigger one regeneration and then a deterministic template reply.
   - Raw markdown tables are stripped.
6. **Cookie → internal MCP isolation:** `POST /api/chat` mints a short-lived (5 min) `internal_mcp` token per turn and revokes it immediately after completion. It never reuses the user's visible MCP token.
7. **On-read order simulator:** No background worker. Stage thresholds are fractions of the order's own `eta_minutes` (`PLACED` 0%, `ACCEPTED` 5%, `PREPARING` 15%, `OUT_FOR_DELIVERY` 55%, `DELIVERED` 100%) scaled by `SIM_SPEED`.

## Database Tables
`users`, `profiles`, `tokens`, `restaurants`, `dishes`, `carts`, `cart_items`, `confirmations`, `orders`, `order_items`, `chat_sessions`, `chat_messages`, `llm_calls`.
