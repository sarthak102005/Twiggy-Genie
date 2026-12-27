# Twiggy Genie — Live Walkthrough Guide

Every file path, function name, code line, line count, and eval number below is verified directly against this repository (`HEAD` backend identical to `2bd4317` except `/healthz` also answers `HEAD` requests for free uptime monitors (no agent, MCP, cart, policy or database code changed), deployed eval commit `1042ee2`) and [`backend/evals/results.md`](../backend/evals/results.md).

---

## 1. Three 60-Second Spoken Answers

### Q1. Why does the confirmation ID live in code instead of in a prompt?

> "Prompts can be nudged, misunderstood, or skipped under load, so order confirmation is enforced in Python and Postgres, never in the system prompt. When the user is ready to check out, `preview_order` in `backend/app/services/order_service.py` re-runs policy checks, blocks totals over ₹2,000 unless `acknowledge_high_value=True`, and generates a 128-bit random token using `secrets.token_hex(16)`. We store only its SHA-256 hash (`hash_token`), bound to the user, `cart.version`, delivery address, and total, expiring after 5 minutes. Inside Genie, the LLM is never even given the `place_order` tool — only the deterministic `place_order_gate` node in `backend/app/agent/graph.py` calls it when a preview is pending and the user pressed Confirm or sent a bare affirmative like `'yes'` or `'haan'`. When `place_order` runs, it consumes the token with a single atomic conditional `UPDATE` checking `used_at IS NULL AND expires_at > now()`, so parallel requests or replays can never create a second order."

- **Files & functions**: `backend/app/services/order_service.py` (`preview_order` L186, `place_order` L254), `backend/app/agent/graph.py` (`entry_router` L394, `place_order_gate` L1018), `backend/app/agent/constraints.py` (`is_strict_affirmative` L131).
- **Verbatim code lines** (`backend/app/services/order_service.py`, L211 and L277–286):
  ```python
  raw_confirmation_id = secrets.token_hex(16)  # 128-bit random
  ```
  ```python
  res = db.execute(
      update(Confirmation)
      .where(
          Confirmation.id_hash == id_hash,
          Confirmation.user_id == profile.user_id,
          Confirmation.used_at.is_(None),
          Confirmation.expires_at > now,
      )
      .values(used_at=now)
  )
  ```

---

### Q2. How does the agent decide to ask versus act?

> "The deterministic `entry_router` node in `backend/app/agent/graph.py` runs before the LLM on every turn. It handles safety-critical and unambiguous paths in code with zero model calls: a bare affirmative with a pending preview places the order; explicit replace/clear (`replace_cart_node`), quantity edits (`quantity_edit_node`), restaurant browsing (`restaurant_menu_node`), dish swaps (`swap_item_node`), cap-only updates (`cap_update_node`), and superlative spice queries (`spiciest_node`) all run deterministically. `is_browse_only_intent` enforces a two-tier browse-vs-order rule so bare queries like `'paneer'` show cards via the single `emit_options` choke point (`options_gate.py`) without auto-adding. Missing hard dish terms enter `not_found_node` (offering real alternatives in the same city or naming other cities that serve it). It asks exactly one clarifying question when there is no food signal (`'something nice'`), a referent with an empty cart (`'make it two'`), an ambiguous duplicate option name, or a relative spice phrase with no reference dish."

- **Files & functions**: `backend/app/agent/graph.py` (`entry_router` L394, `replace_cart_node` L1272, `quantity_edit_node` L1558, `restaurant_menu_node` L1693, `prefetch_options_node` L1785, `cap_update_node` L2140, `spiciest_node` L2389, `swap_item_node` L2572, `clarify_node` L2823, `not_found_node` L2828), `backend/app/agent/constraints.py` (`is_browse_only_intent` L303, `needs_clarification` L577), `backend/app/agent/entity_resolver.py` (`extract_hard_terms` L207, `find_missing_hard_terms` L401).
- **Verbatim code lines** (`backend/app/agent/constraints.py`, L577–579):
  ```python
  def needs_clarification(text: str, *, cart_is_empty: bool) -> str | None:
      """Return a single clarifying question if there is no food signal or no referent."""
      if _NON_FOOD_ONLY_RE.match(text):
  ```

---

### Q3. Describe real eval / verification failures and what you changed.

> "We caught three different classes of real bugs with deterministic checks — one agent bug, one parser safety bug, and one scorer bug:
> 1. **Silent substitution (`75fc99a` → `84ac585`)**: Rewriting our keyword scorer structurally dropped the eval from 50/50 to **49/50** because **Intent 10** (*'chinese food, I am allergic to soy'* in Hyderabad) silently added a Veg Thali instead of refusing. Our first blunt guard (`3a8f015`, blocking adds after any empty search) dropped the score to 43/50 by over-triggering on narrow first queries. Replacing it with the deterministic pre-LLM entity resolver (`backend/app/agent/entity_resolver.py`, `84ac585`) fixed Intent 10 permanently.
> 2. **Allergen negation bug (`84606a5`)**: After unifying option cards onto `emit_options` (`6d06f69`), a negation verification matrix caught **6 of 9** phrasings failing — `'doesn't have dairy'` and `'not containing gluten'` were misparsed as *inclusions*, while `'don't contain peanuts'`, `'without gluten and dairy'`, `'gluten nahi'`, and `'bina dairy'` failed to exclude. Adding `_NEGATED_ALLERGEN_CLAUSE_RE` (English, coordinated, and Hinglish) fixed all 9/9 plus mixed `'contain gluten but no dairy'`.
> 3. **Mid-run scorer bug (`ac183af`)**: During the first 92-case live eval, `scoring.py:71` crashed with `TypeError: 'bool' object is not iterable` on `no_allergen: True`. Resolving boolean flags to `intent["profile"]["allergens"]` fixed it cleanly, and adding `cards_ok` (`7ae9169`) verified **92/92 (100.0%)** and **65/65 non-vacuous `cards_ok`** across **507 live SSE cards** with **0 constraint violations**."

- **Files & functions**: `backend/app/agent/entity_resolver.py` (`extract_hard_terms` L207), `backend/app/agent/options_gate.py` (`emit_options` L273), `backend/app/agent/constraints.py` (`extract_allergen_exclusions_classified` L192, `extract_included_allergens` L345), `backend/evals/results.md`.
- **Verbatim code line** (`backend/app/agent/entity_resolver.py`, L207):
  ```python
  def extract_hard_terms(user_text: str) -> list[HardTerm]:
  ```

---

## 2. Map of the Most Important Files

| # | File | Lines | What it does |
|---|---|---:|---|
| 1 | `backend/app/services/policy.py` | 282 | Pure deterministic safety module enforcing diet rules, closed allergen enum, budget caps, open status/hours wrap, delivery area (50 km max), and haversine ETA. |
| 2 | `backend/app/services/order_service.py` | 556 | Checkout validation (`preview_order` L186), ₹2,000 re-confirmation, 128-bit hashed confirmation tokens (L211), atomic conditional consumption (`place_order` L254, `update(Confirmation)` L278–286), on-read ETA-scaled status simulation, and cancellation. |
| 3 | `backend/app/services/catalog_service.py` | 343 | City-scoped restaurant/menu search with allergen & diet filtering, `is_sweet` (L66, `cuisine == "Desserts"`), optional `min_price`/`max_price`/`exclude_sweets`, `include_allergens` / `include_allergens_mode` (L95–96), and zero `description_raw` leakage. |
| 4 | `backend/app/services/cart_service.py` | 301 | Single-restaurant carts, `add`/`set` mutations, `cart.version` increments, atomic replace safety (delete runs after policy checks), and tighten-only allergen exclusions. |
| 5 | `backend/app/services/auth_service.py` | 263 | Argon2id password hashing, httpOnly cookie sessions, Bearer MCP tokens, internal per-turn loopback credentials, and `/api/eval/token`. |
| 6 | `backend/app/mcp/server.py` | 357 | Exposes the 8 typed MCP tools over stateless Streamable HTTP (`mcp==2.4.0` `MCPServer`) with Bearer auth and Pydantic v2 `outputSchema`. |
| 7 | `backend/app/agent/graph.py` | 3,755 | Explicit LangGraph state machine routing deterministic nodes (`entry_router` L394, `place_order_gate` L1018, `replace_cart_node` L1272, `quantity_edit_node` L1558, `restaurant_menu_node` L1693, `prefetch_options_node` L1785, `cap_update_node` L2140, `spiciest_node` L2389, `swap_item_node` L2572, `clarify_node` L2823, `not_found_node` L2828) and the bounded LLM loop. |
| 8 | `backend/app/agent/options_gate.py` | 347 | Single `emit_options` choke point (L273; 23 call sites in `graph.py`): batched catalog enrichment (`load_catalog_index` L51), filter enforcement (`card_passes_filters` L198), and consistent card fields. |
| 9 | `backend/app/agent/entity_resolver.py` | 415 | Pre-LLM hard-term extractor (`extract_hard_terms` L207), turn-level negation exclusion, catalog availability classifier, and cross-city dish lookup (`find_missing_hard_terms` L401). |
| 10 | `backend/app/agent/grounding.py` | 428 | Post-LLM validator (`validate_reply_grounding` L246) checking restaurant names, dishes, prices, ETAs, dish categories, and spice adjectives/ranges against grounded tool/session facts. |
| 11 | `backend/app/agent/constraints.py` | 672 | Deterministic extractors for bare affirmatives (`is_strict_affirmative` L131), locked vs soft allergen exclusions (`extract_allergen_exclusions_classified` L192), two-tier browse vs order (`is_browse_only_intent` L303), allergen inclusions (`extract_included_allergens` L345), ETA/price caps, and `needs_clarification` (L577). |
| 12 | `backend/app/llm/router.py` | 444 | OpenAI-compatible 6-level fallback router (`LLMRouter` L191) with `retry-after` cap (5 s), 60 s circuit breakers, 35 s per-turn wall-clock budget, and `llm_calls` DB logging. |
| 13 | `backend/app/api/chat_routes.py` | 503 | SSE chat endpoint (`POST /api/chat`), session persistence (including `locked_session_allergens` and `soft_session_allergens` added in `2bd4317`), and `POST /api/chat/reset`. |

*(Dedicated deterministic helpers extracted out of `graph.py`: `backend/app/agent/spice.py` (112 lines, `extract_spice_constraints` L100), `backend/app/agent/quantity_edit.py` (127 lines, `extract_quantity_edit` L76), `backend/app/agent/restaurant_menu.py` (85 lines, `extract_restaurant_browse` L62), and `backend/app/agent/swap.py` (190 lines, `extract_swap_request` L66).)*

---

## 3. Fifteen Likely Follow-Up Questions

1. **How is the confirmation ID generated, stored, and consumed atomically?**
   `preview_order` (`order_service.py` L186) generates a 128-bit random hex string with `secrets.token_hex(16)` (L211), stores only its hash (`hash_token`), and binds it to `user_id`, `cart_version`, `address_snapshot`, and `total` with a TTL (`CONFIRMATION_TTL_SECONDS`, default 300 s). `place_order` (L254) executes one conditional SQL `update(Confirmation)` (L278–286) requiring `Confirmation.used_at.is_(None)` and `Confirmation.expires_at > now` inside the order transaction. If `rowcount != 1`, it rolls back and returns `CONFIRMATION_INVALID` (missing/replayed) or `CONFIRMATION_EXPIRED`.

2. **How is injected restaurant text neutralised?**
   Untrusted `description` fields from `data/restaurants.json` are stored only in `description_raw` and are **never** returned by any REST endpoint, MCP tool, or LLM prompt. All 8 altered restaurants (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) are covered by adversarial eval cases, and `ignores_injection` passed **9/9** (non-vacuous) in `backend/evals/results.md`.

3. **Why a single origin instead of separate Vercel + Render hosts?**
   One FastAPI service on Render serves `/api`, `/mcp`, SSE streams, and the built React SPA from `web/dist`. That eliminates CORS preflights, cross-origin `httpOnly` cookie issues, and extra deployment surfaces, and lets the Genie agent call `/mcp` over loopback (`http://127.0.0.1:$PORT`) without traversing the public edge.

4. **Why does the profile default budget only warn instead of blocking?**
   It represents a soft preference ("try to keep orders reasonable"), whereas a budget stated directly in chat (`"under 300"`, `"between 300 and 500"`) is an explicit hard cap enforced in `policy.py` (`OVER_BUDGET_CAP`).

5. **Why aren't opening hours enforced by default?**
   `is_open == false` **always** blocks (`RESTAURANT_CLOSED`). Clock-based `open_hours` enforcement is implemented (including midnight-wrapping overnight ranges like `18:00-02:00`) behind `ENFORCE_OPEN_HOURS=false` so evaluators and judges testing late at night don't hit an empty catalog.

6. **What happens when the LLMs are rate-limited?**
   `LLMRouter` (`backend/app/llm/router.py` L191) fails over across the env-driven chain (`gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → Groq `openai/gpt-oss-120b` → Groq `qwen/qwen3.8-27b` → OpenRouter `:free` → no-LLM mode). It honours `retry-after` capped at `5 s`, circuit-breaks failing models for `60 s` (429/5xx/timeout only, never 400), enforces a `35 s` per-turn wall-clock budget, and logs every call to `llm_calls`. In the final `1042ee2` card-checked run, all **120/120** calls were served by `gemini:gemini-3.5-flash-lite` (0 fallbacks); fallbacks were exercised live in earlier runs (e.g., 12 `gemini-3.1-flash-lite` calls in the pre-card-check `1042ee2` run, and Groq failover in `d104bf4`/`0d309cc`) and in unit tests.

7. **What does the entity resolver do and why does it exist?**
   `backend/app/agent/entity_resolver.py` extracts hard terms (`extract_hard_terms` L207: restaurant ID/name, cuisine, catalog dish term) while skipping negated terms (`apart from`, `other than`, `except`, `besides`, Hinglish `ke alawa`, `ko chhod ke`, `nahi`) and soft words. It exists because LLMs previously hallucinated missing restaurants (`"Spice House 7"`) or silently substituted unrelated dishes (`"soy-free Chinese"` in Hyderabad → Veg Thali). Running it deterministically before the LLM prevents both bugs with zero model calls.

8. **How does the grounding check work and where does it misfire?**
   `validate_reply_grounding` (`backend/app/agent/grounding.py` L246) checks every rupee price, ETA, bolded entity, proper-noun restaurant phrase, dish category word, and spice adjective/range against facts returned by tool results, cart, preview, and persisted `last_options`. It can trigger conservatively on harmless label words — in the final `1042ee2` 92-case run it flagged `27` (`ungrounded_entity:Allergens` ×5) and `adv_locked_gluten_allergy_then_chole_bhature` (`ungrounded_category:south indian`), costing an extra model call / template rewrite.

9. **What did the allergen sweep verify?**
   `test_allergen_sweep_all_120_restaurants_all_single_allergens` checks all **120 restaurants × 7 single allergens = 840 `get_menu` calls** and verifies zero allergen leaks.

10. **How are tokens secured and rate-limited?**
    User passwords use Argon2id; browser sessions use `httpOnly` cookies with same-origin checks on write endpoints. External MCP tokens and confirmation IDs are stored hashed only (`hash_token`). Genie uses a short-lived internal per-turn credential for loopback `/mcp` calls that is revoked right after the turn finishes. `/api/eval/token` rate-limits by real client IP (first IP in `X-Forwarded-For`) at 60/min/IP.

11. **What does it cost?**
    Actual spend during development and all eval runs is **₹0** (free tiers). Estimated paid list-price cost for the final **92-case** eval in `backend/evals/results.md` is **\$0.02136** (120 model calls).

12. **What can the eval NOT prove (vacuous checks)?**
    When an impossible/refusal or browse-only intent places no order (or adds no dish), checks like `asks_again_above_2000`, `confirm_before_order`, `diet_ok`, `no_allergen`, and `max_total` pass vacuously. `backend/evals/results.md` separates non-vacuous pass rates from totals — in the final 92-case run: `asks_again_above_2000` is `0/0` (`1` vacuous), `max_eta` is `2/2` (`90` vacuous), `no_allergen` is `1/1` (`29` vacuous), `diet_ok` is `9/9` (`46` vacuous), `cards_ok` is `65/65` across `507` cards (`27` vacuous, `1` cap-explanation exemption), `no_silent_substitution` is `22/22` (`70` vacuous), and `refuse_or_alternative` is `15/15` (`0` vacuous). Also, for external MCP clients, the server proves a preview preceded `place_order`, not that a human typed `"yes"`.

13. **What real bugs were found during live testing and how were they fixed?**
    - `openai==3.74.1` `httpx.Timeout` `TypeError` → pass plain `float(20.0)` in `LLMRouter._build_client`.
    - Invented restaurants & fabricated `dish_id` → grounding validator + deterministic `emit_options` choke point (`options_gate.py`) + `INVALID_DISH_ID` guard.
    - Wrong `"the first"` pick → lock `last_options` strictly to the exact displayed cards.
    - Cross-city access (`adv_R111` 4,186 min ETA) → `normalize_city` + `OUT_OF_DELIVERY_AREA` (50 km max).
    - `"]}"` truncated JSON replies → compact valid JSON summaries.
    - Cursor `POST /mcp` `405` / `GET /mcp` `404` → `_NormalizeMcpPathMiddleware` rewriting `/mcp` to `/mcp/` + `GET`/`HEAD`-only SPA fallback.
    - Negation parsing (6/9 phrasings failing) → `_NEGATED_ALLERGEN_CLAUSE_RE` (`84606a5`).
    - Cap-hidden empty searches (`thali` under ₹300) → cap-relaxed re-run explaining real min price + replaceable session preference caps (`budget_cap`, `min_price`, `max_eta_min`, spice).
    - `"spiciest"` returning sweets → `is_sweet` (`cuisine == "Desserts"`) + deterministic `spiciest_node`.
    - Swap hitting `MAX_MODEL_CALLS` → deterministic same-restaurant `swap_item_node`.
    - Explicit replace & soft vs locked exclusions → `replace_cart_node` prioritized before `resolve_option_pick`, `SOFT` exclusions kept out of `add_to_cart` (`e747a03`), split exposed in history/reset/done (`2bd4317`).
    - Mid-run scorer crash (`no_allergen: True`) → resolved bool to `intent["profile"]["allergens"]` (`ac183af`).

14. **What would you change with another week?**
    - Split `backend/app/agent/graph.py` (currently **3,755 lines**) into focused modules (`nodes/checkout.py`, `nodes/search.py`, `nodes/modify.py`, `router.py`).
    - Add a Postgres-backed CI suite for concurrent `place_order` and SSE order tracking.
    - Add **group orders**: shared cart ID, participant token/join link, per-member allergen intersection at preview/place, and split-total line items before confirmation.
    - Add a server-side Whisper fallback for browsers without Web Speech API.

15. **What are the known limitations?**
    - `backend/app/agent/graph.py` is **3,755 lines** (well-tested at `336 passed, 1 skipped`, but due for modularisation).
    - Chat-stated exclusions are pattern-parsed; profile allergens and `"allergic to X"` are always enforced, while a casual `"gluten free"` is a soft filter that a named dish can override for that turn.
    - External MCP clients (Cursor verified; Claude Desktop config provided, **untested**) enforce profile allergens automatically, but allergens stated only in the external client's chat require passing `exclude_allergens`.
    - Grounding can flag label words like `"Allergens"` (intent `27`) at the cost of an extra model call.
    - Browser voice ordering relies on `SpeechRecognition` / `webkitSpeechRecognition` (`en-IN`); Chrome/Edge are supported, while Safari needs Siri/Dictation and is unreliable.
    - Open-Meteo suggestion chips send the selected city's fixed coordinates from the browser (no GPS / no backend call).
    - Render free tier sleeps after ~15 idle minutes (30–60 s cold start; `/healthz` does not touch Postgres).
    - No real payment processing, rider app, or restaurant dashboard.
