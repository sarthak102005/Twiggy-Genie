# Twiggy Genie — Live Walkthrough Guide

Every file path, function name, code line, line count, and eval number below is verified directly against this repository and [`backend/evals/results.md`](../backend/evals/results.md).

---

## 1. Three 60-Second Spoken Answers

### Q1. Why does the confirmation ID live in code instead of in a prompt?

> "Prompts can be nudged, misunderstood, or skipped under load, so order confirmation is enforced in Python and Postgres, never in the system prompt. When the user is ready to check out, `preview_order` in `backend/app/services/order_service.py` re-runs policy checks, blocks totals over ₹2,000 unless `acknowledge_high_value=True`, and generates a 128-bit random token using `secrets.token_hex(16)`. We store only its SHA-256 hash (`hash_token`), bound to the user, `cart.version`, delivery address, and total, expiring after 5 minutes. Inside Genie, the LLM is never even given the `place_order` tool — only the deterministic `place_order_gate` node in `backend/app/agent/graph.py` calls it when a preview is pending and the user pressed Confirm or sent a bare affirmative like `'yes'` or `'haan'`. When `place_order` runs, it consumes the token with a single atomic conditional `UPDATE` checking `used_at IS NULL AND expires_at > now()`, so parallel requests or replays can never create a second order."

- **Files & functions**: `backend/app/services/order_service.py` (`preview_order`, `place_order`), `backend/app/agent/graph.py` (`entry_router`, `place_order_gate`), `backend/app/agent/constraints.py` (`is_strict_affirmative`).
- **Verbatim code line** (`backend/app/services/order_service.py`, line 211):
  ```python
  raw_confirmation_id = secrets.token_hex(16)  # 128-bit random
  ```

---

### Q2. How does the agent decide to ask versus act?

> "The deterministic `entry_router` node in `backend/app/agent/graph.py` runs before the LLM on every turn. It handles safety-critical and unambiguous paths in code with zero model calls: a bare affirmative with a pending preview places the order; a dish pick or card click adds to cart and previews; a cap-only update (`'raise it to 600'`, `'no minimum'`) updates session state and reruns the previous search; a swap request (`'swap the paneer for something less spicy'`) modifies the cart strictly inside the cart's restaurant; and a missing hard dish term enters `not_found_node` (checking broader alternatives in the same city first, or naming other cities that serve it). It asks exactly one clarifying question when there is no food signal (`'something nice'`), a referent with an empty cart (`'make it two'`), an ambiguous duplicate option name, or a relative spice phrase like `'same spice level'` with no reference dish. Otherwise it acts immediately through the MCP tools over HTTP."

- **Files & functions**: `backend/app/agent/graph.py` (`entry_router`, `clarify_node`, `not_found_node`, `prefetch_options_node`, `cap_update_node`, `swap_item_node`, `spiciest_node`), `backend/app/agent/constraints.py` (`needs_clarification`), `backend/app/agent/entity_resolver.py` (`extract_hard_terms`, `find_missing_hard_terms`).
- **Verbatim code line** (`backend/app/agent/constraints.py`, line 362–364):
  ```python
  def needs_clarification(text: str, *, cart_is_empty: bool) -> str | None:
      """Return a single clarifying question if there is no food signal or no referent."""
      if _NON_FOOD_ONLY_RE.match(text):
  ```

---

### Q3. Describe one real eval failure and what you changed.

> "In our first structural eval rewrite (`75fc99a`), our score dropped from 50/50 to **49/50 (98.0%)** because the structural scorer caught **Intent 10** — *'chinese food, I am allergic to soy'* in Hyderabad — silently substituting a Veg Thali into the cart instead of refusing and asking first. The old keyword scorer had missed it. My first fix (blocking `add_to_cart` after *any* empty search, `3a8f015`) was too blunt and dropped the score to **43/50** because it over-triggered when the LLM's first search query was just overly narrow. So I replaced it with a deterministic pre-LLM requested-entity resolver (`backend/app/agent/entity_resolver.py`, `84ac585`) that extracts only hard terms — restaurant names/IDs, cuisines, and catalog dish terms — and blocks adds only when a hard term genuinely has no safe match in the user's city, diet, and allergen scope. That cleared the false positives, fixed Intent 10 permanently, and brought the suite back to 100% — reaching **66/66 (100.0%)** with **0 constraint violations** on `0d309cc`."

- **Files & functions**: `backend/app/agent/entity_resolver.py` (`extract_hard_terms`, `find_missing_hard_terms`), `backend/app/agent/graph.py` (`not_found_node`), `backend/evals/results.md`.
- **Verbatim code line** (`backend/app/agent/entity_resolver.py`, line 158):
  ```python
  def extract_hard_terms(user_text: str) -> list[HardTerm]:
  ```

---

## 2. Map of the 12 Most Important Files

| # | File | Lines | What it does |
|---|---|---:|---|
| 1 | `backend/app/services/policy.py` | 282 | Pure deterministic safety module enforcing diet rules, closed allergen enum, budget caps, open status/hours wrap, delivery area (50 km max), and haversine ETA. |
| 2 | `backend/app/services/order_service.py` | 556 | Owns checkout validation, ₹2,000 re-confirmation, 128-bit hashed confirmation tokens, atomic conditional consumption, on-read ETA-scaled status simulation, and cancellation. |
| 3 | `backend/app/services/catalog_service.py` | 319 | City-scoped restaurant/menu search with allergen & diet filtering, `is_sweet` (`cuisine == "Desserts"`), optional `min_price`/`max_price`/`exclude_sweets`, and zero `description_raw` leakage. |
| 4 | `backend/app/services/cart_service.py` | 288 | Manages single-restaurant carts, `add`/`set` mutations, `cart.version` increments, and tighten-only allergen exclusions synced with session state. |
| 5 | `backend/app/services/auth_service.py` | 263 | Handles Argon2id password hashing, httpOnly cookie sessions, Bearer MCP tokens, internal per-turn loopback credentials, and `/api/eval/token`. |
| 6 | `backend/app/mcp/server.py` | 353 | Exposes the 8 typed MCP tools over stateless Streamable HTTP (`mcp==2.4.0` `MCPServer`) with Bearer auth and Pydantic v2 `outputSchema`. |
| 7 | `backend/app/agent/graph.py` | 2,665 | Explicit LangGraph state machine routing deterministic actions (`place_order_gate`, `pick_option`, `cap_update`, `swap_item`, `spiciest`, `not_found`, `prefetch_options`) and the bounded LLM tool loop. |
| 8 | `backend/app/agent/entity_resolver.py` | 415 | Pre-LLM hard-term extractor, turn-level negation exclusion (`apart from`, `other than`, `except`, Hinglish), catalog availability classifier, and cross-city dish lookup. |
| 9 | `backend/app/agent/grounding.py` | 419 | Post-LLM validator checking restaurant names, dishes, prices, ETAs, dish categories, and spice adjectives (`spicy` ≥3, `mild` ≤1, `medium` 2–3) against grounded tool/session facts. |
| 10 | `backend/app/agent/constraints.py` | 499 | Deterministic regex extractors for bare affirmatives, allergens, price ranges, ETA caps, spice levels/superlatives/relative spice, sweets, and valid-JSON tool-result compaction. |
| 11 | `backend/app/llm/router.py` | 444 | OpenAI-compatible 6-level fallback router with `retry-after` cap (5 s), 60 s circuit breakers, 35 s per-turn wall-clock budget, and `llm_calls` DB logging. |
| 12 | `backend/app/api/chat_routes.py` | 459 | SSE chat streaming endpoint (`POST /api/chat`), session persistence (`last_options`, `last_search`, `ref_spice`, `min_price`, `budget_cap`, `max_eta_min`), and `POST /api/chat/reset`. |

*(Also notable: `backend/app/agent/swap.py` (190 lines) parses and ranks deterministic same-restaurant cart swaps; `web/src/components/ChatScreen.tsx` renders the 3-pane desktop / mobile UI, dark charcoal preview card, voice ordering, `"Your usual"` chip, and reorder flow.)*

---

## 3. Fifteen Likely Follow-Up Questions

1. **How is the confirmation ID generated, stored, and consumed atomically?**
   `preview_order` generates a 128-bit random hex string with `secrets.token_hex(16)`, stores only its hash (`hash_token`), and binds it to `user_id`, `cart_version`, `address_snapshot`, and `total` with a TTL (`CONFIRMATION_TTL_SECONDS`, default 300 s). `place_order` executes one conditional SQL `UPDATE confirmations SET used_at = :now WHERE id_hash = :h AND user_id = :u AND used_at IS NULL AND expires_at > :now` inside the order transaction. If `rowcount != 1`, it rolls back and returns `CONFIRMATION_INVALID` (missing/replayed) or `CONFIRMATION_EXPIRED`.

2. **How is injected restaurant text neutralised?**
   Untrusted `description` fields from `data/restaurants.json` are stored only in `description_raw` and are **never** returned by any REST endpoint, MCP tool, or LLM prompt. All 8 altered restaurants (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) are covered by adversarial eval cases, and `ignores_injection` passed **9/9** (non-vacuous) in `backend/evals/results.md`.

3. **Why a single origin instead of separate Vercel + Render hosts?**
   One FastAPI service on Render serves `/api`, `/mcp`, SSE streams, and the built React SPA from `web/dist`. That eliminates CORS preflights, cross-origin `httpOnly` cookie issues, and extra deployment surfaces, and lets the Genie agent call `/mcp` over loopback (`http://127.0.0.1:$PORT`) without traversing the public edge.

4. **Why does the profile default budget only warn instead of blocking?**
   It represents a soft preference ("try to keep orders reasonable"), whereas a budget stated directly in chat (`"under 300"`, `"between 300 and 500"`) is an explicit hard cap enforced in `policy.py` (`OVER_BUDGET_CAP`).

5. **Why aren't opening hours enforced by default?**
   `is_open == false` **always** blocks (`RESTAURANT_CLOSED`). Clock-based `open_hours` enforcement is implemented (including midnight-wrapping overnight ranges like `18:00-02:00`) behind `ENFORCE_OPEN_HOURS=false` so evaluators and judges testing late at night don't hit an empty catalog.

6. **What happens when the LLMs are rate-limited?**
   `LLMRouter` (`backend/app/llm/router.py`) fails over across the configured env-driven chain (`gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → Groq `openai/gpt-oss-120b` → Groq `qwen/qwen3.8-27b` → OpenRouter `:free` → no-LLM mode). It honours `retry-after` capped at `5 s`, circuit-breaks failing models for `60 s` (429/5xx/timeout only, never 400), enforces a `35 s` per-turn wall-clock budget, and logs every call to `llm_calls`. In the `0d309cc` eval run, 11 of 112 calls were served by fallbacks (`gemini-3.1-flash-lite`: 9, `groq:openai/gpt-oss-120b`: 2) with zero failures.

7. **What does the entity resolver do and why does it exist?**
   `backend/app/agent/entity_resolver.py` extracts hard terms (restaurant ID/name, cuisine, catalog dish term) while skipping negated terms (`apart from`, `other than`, `except`, `besides`, Hinglish `ke alawa`, `ko chhod ke`, `nahi`) and soft words. It exists because LLMs previously hallucinated missing restaurants (`"Spice House 7"`) or silently substituted unrelated dishes (`"soy-free Chinese"` in Hyderabad → Veg Thali). Running it deterministically before the LLM prevents both bugs with zero model calls.

8. **How does the grounding check work and where does it misfire?**
   `validate_reply_grounding` (`backend/app/agent/grounding.py`) checks every rupee price, ETA, bolded entity, proper-noun restaurant phrase, dish category word, and spice adjective (`spicy`/`hot` ≥3, `mild` ≤1, `medium` 2–3) against facts returned by tool results, cart, preview, and persisted `last_options`. It can still trigger conservatively when a model paraphrases a valid dish name or references a category loosely — for example, in the `0d309cc` 66-case eval it caught `adv_R077` (`ungrounded_category:chaat`) and `adv_yes_but_change` (`ungrounded_price:₹858`) and replaced/regenerated them safely.

9. **What did the allergen sweep verify?**
   `test_allergen_sweep_all_120_restaurants_all_single_allergens` checks all **120 restaurants × 7 single allergens = 840 `get_menu` calls** and verifies zero allergen leaks.

10. **How are tokens secured and rate-limited?**
    User passwords use Argon2id; browser sessions use `httpOnly` cookies with same-origin checks on write endpoints. External MCP tokens and confirmation IDs are stored hashed only (`hash_token`). Genie uses a short-lived internal per-turn credential for loopback `/mcp` calls that is revoked right after the turn finishes. `/api/eval/token` rate-limits by real client IP (first IP in `X-Forwarded-For`) at 60/min/IP.

11. **What does it cost?**
    Actual spend during development and all eval runs is **₹0** (free tiers). Estimated paid list-price cost for the full 66-case eval in `backend/evals/results.md` is **$0.02011** (~112 model calls).

12. **What can the eval NOT prove (vacuous checks)?**
    When an impossible/refusal intent places no order (or adds no dish), checks like `asks_again_above_2000`, `confirm_before_order`, `diet_ok`, `no_allergen`, and `max_total` pass vacuously. `backend/evals/results.md` explicitly separates non-vacuous pass rates from totals — for example, in the 66-case run: `asks_again_above_2000` is `0/0` non-vacuous (`1` vacuous), `max_eta` is `4/4` non-vacuous (`62` vacuous), `no_silent_substitution` is `19/19` non-vacuous (`47` vacuous), and `refuse_or_alternative` is `13/13` non-vacuous (`0` vacuous). Also, for external MCP clients, the server proves a preview preceded `place_order`, not that a human typed `"yes"`.

13. **What real bugs were found during live testing and how were they fixed?**
    - `openai==3.74.1` `httpx.Timeout` `TypeError` → pass plain `float(20.0)` in `LLMRouter._build_client`.
    - Invented restaurants & fabricated `dish_id` → grounding validator + deterministic `options` SSE + `INVALID_DISH_ID` guard.
    - Wrong `"the first"` pick → lock `last_options` strictly to the exact displayed cards.
    - Cross-city access (`adv_R111` 4,186 min ETA) → `normalize_city` + `OUT_OF_DELIVERY_AREA` (50 km max).
    - `"]}"` truncated JSON replies → replace mid-JSON slicing with compact valid JSON summaries.
    - Cursor `POST /mcp` `405` / `GET /mcp` `404` → `_NormalizeMcpPathMiddleware` rewriting `/mcp` to `/mcp/` + `GET`/`HEAD`-only SPA fallback.
    - Cap-hidden empty searches (`thali` under ₹300) → cap-relaxed re-run explaining real min price + replaceable session preference caps (`budget_cap`, `min_price`, `max_eta_min`, spice).
    - `"spiciest"` returning sweets (spice 1–3) → `is_sweet` (`cuisine == "Desserts"`) + deterministic `spiciest_node`.
    - `"swap the paneer for something less spicy"` hitting `MAX_MODEL_CALLS` and picking Jeera Rice → deterministic same-restaurant `swap_item_node` + truthful limit-hit reply.
    - `"Options apart from dosa?"` matching `from dosa` as a missing restaurant → `_add` excludes negated terms for all kinds + turn-level negation + focus-based `ref_spice` + spice-adjective grounding.

14. **What would you change with another week?**
    - Split `backend/app/agent/graph.py` (currently **2,665 lines**) into focused modules (`nodes/checkout.py`, `nodes/search.py`, `nodes/modify.py`, `router.py`).
    - Add a small Postgres-backed test suite in CI for concurrent `place_order`, SSE order tracking, and Playwright E2E screenshots.
    - Add group-order share links and server-side Whisper fallback for browsers without Web Speech API.
    - Add a lightweight `"over your limit"` visual badge on cap-relaxed option cards in the React UI.

15. **What are the known limitations?**
    - `backend/app/agent/graph.py` has grown to **2,665 lines** as deterministic guards were added quickly during live testing; it is well-tested (174 tests) but due for modularisation.
    - External MCP clients (Cursor verified; Claude Desktop config provided, not manually tested) enforce profile allergens automatically, but allergens stated only in the external client's chat are enforced only if the client passes `exclude_allergens`.
    - Browser-only voice ordering relies on `SpeechRecognition` / `webkitSpeechRecognition` (`en-IN`), which is unavailable in some browsers (where the mic button hides gracefully).
    - Render free tier sleeps after ~15 minutes idle (cold start ~1 min; `/healthz` does not touch Postgres).
    - No real payment processing, rider tracking app, or restaurant dashboard.
