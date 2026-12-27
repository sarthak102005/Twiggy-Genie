# Twiggy Genie

Order food from any AI assistant, over MCP.

Built for the **India AI Open** hackathon (Round 2: AI Engineer — Build).

> **Core principle:** The LLM proposes; deterministic Python code and Postgres transactions decide. Allergens, diet, budget caps, closed restaurants, the ₹2,000 re-confirmation, and order confirmation are enforced in service code and database transactions — never only in a prompt.

- **Live URL**: `https://twiggy-genie-dij7.onrender.com`
- **Architecture**: [`ARCHITECTURE.md`](ARCHITECTURE.md)
- **Design Decisions & Real Failures Fixed**: [`docs/DECISIONS.md`](docs/DECISIONS.md)
- **Solution Design**: [`docs/Twiggy_Genie_Solution_Design_v2.1.pdf`](docs/Twiggy_Genie_Solution_Design_v2.1.pdf)

---

## Features
- **Single-origin FastAPI + React (Vite + TypeScript + Tailwind)** serving REST `/api`, MCP `/mcp`, SSE streams, and the built UI from `web/dist`.
- **Stateless Streamable HTTP MCP server (`mcp==2.4.0`)** with all 8 typed tools (`inputSchema` + `outputSchema`), Bearer auth (`401` without token), and `destructiveHint: true` on `place_order` and `cancel_order`.
- **LangGraph agent with deterministic confirmation gate**: the LLM never receives `place_order`. Only a Confirm click (bound to the displayed `confirmation_id`) or a strict bare affirmative (`"yes"`, `"haan"`, `"confirm"`) matching the shown preview places an order.
- **Profile vs session constraints**: profile diet and allergens are **permanent** safety rules enforced on every tool and never altered by chat or reset. Session constraints (e.g., `"no soy"`, `"under ₹300"`) are **temporary**, shown as small chips above the chat input, and resettable anytime via **New order** (`POST /api/chat/reset`, which leaves profile rules and placed orders untouched and clears the cart only when confirmed).
- **Browser-only voice ordering (`web/src/voice.ts`)**: push-to-talk mic button using the Web Speech API (`SpeechRecognition` / `webkitSpeechRecognition`, `lang="en-IN"`) plus optional spoken replies via `speechSynthesis` (off by default, remembered in `localStorage`). **No audio hits the Twiggy Genie backend** — zero server transcription, zero `MediaRecorder`, zero new dependencies.

### Voice Ordering
- **Supported browsers**: Chromium browsers (Chrome, Edge) and Safari support `SpeechRecognition` / `webkitSpeechRecognition`; where unsupported (e.g., Firefox), the mic button is hidden automatically.
- **Privacy note**: Chrome sends microphone audio to Google's browser speech service to transcribe it. Twiggy Genie's server only receives the final text message after you approve it.
- **Safety rule**: Spoken bare confirmations (`"yes"`, `"yeah"`, `"haan"`, `"confirm"`, `"place it"`, `"ok"`) are **never auto-sent**. When a preview is pending, Genie scrolls to the preview card, highlights the **Confirm & place** button, and asks you to tap Confirm. All other voice transcripts show a visible **1.5 s cancellable countdown** before sending.
- **6-level LLM fallback router**: Gemini 3.5 Flash-Lite → Gemini 3.1 Flash-Lite → Groq `openai/gpt-oss-120b` → Groq `qwen/qwen3.8-27b` → OpenRouter `openrouter/free` → deterministic no-LLM filter mode.
- **Grounded replies & real dish cards**: `options` SSE emitted straight from structured `search_restaurants` results, invented `dish_id`s blocked before `/mcp/`, hallucinated entities caught in code, markdown tables stripped.
- **ETA-scaled on-read order simulator** with 15 s SSE heartbeats, backoff reconnect, visibility re-fetch, and 10 s polling fallback.

---

## Local Setup

```powershell
# Backend
cd backend
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Environment (copy .env.example -> .env and fill DATABASE_URL + API keys)
# Apply schema & seed 120 restaurants / 3,000 dishes
alembic upgrade head
python -m scripts.seed

# Run server (serves API, /mcp, and built web/dist)
uvicorn app.main:app --reload
```

### Rebuilding & committing `web/dist`
```powershell
cd web
npm install
npm run build
git add -f dist
```
`web/dist` is committed so Render can serve the compiled frontend immediately (and `render.yaml` also runs `npm --prefix web ci && npm --prefix web run build`).

---

## Getting a Test Token

Create a fresh isolated `is_eval` user and bearer token (rate limited 60/min/IP via `X-Forwarded-For`):

```bash
curl -X POST https://<your-render-service>.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 300}'
```

Or sign up in the web UI and click **Generate MCP token** in the **Profile** tab (shown once, revocable).

---

## Connecting External MCP Clients

### MCP Inspector
- **Transport**: Streamable HTTP
- **URL**: `https://<your-render-service>.onrender.com/mcp`
- **Header**: `Authorization: Bearer <token>`

### Cursor (`~/.cursor/mcp.json`)
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://<your-render-service>.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}
```

### Claude Desktop (`claude_desktop_config.json`)
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://<your-render-service>.onrender.com/mcp",
        "--header",
        "Authorization: Bearer <token>"
      ]
    }
  }
}
```

---

## Environment Variables & `SIM_SPEED`

See [`.env.example`](.env.example) for all names (`DATABASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `LLM_CHAIN`, `APP_BASE_URL`, `ENFORCE_OPEN_HOURS`, `SIM_SPEED`, `CONFIRMATION_TTL_SECONDS`).

### Order Simulator Stage Timings (scaled to placement ETA)
Example for a **25-minute ETA** order:

| Stage | Fraction of ETA | `SIM_SPEED=1` | `SIM_SPEED=4` |
|---|---|---|---|
| `PLACED` | 0% | `0:00` | `0:00` |
| `ACCEPTED` | 5% | `1:15` | `0:19` |
| `PREPARING` | 15% | `3:45` | `0:56` |
| `OUT_FOR_DELIVERY` | 55% | `13:45` | `3:26` |
| `DELIVERED` | 100% | `25:00` | `6:15` |
| **Cancel window** | `PLACED` + `ACCEPTED` | `0:00 – 3:45` | `0:00 – 0:56` |

---

## Running Tests & Evals

```powershell
cd backend
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -q

# Resumable eval runner (pace with --delay to stay inside free-tier limits)
.\.venv\Scripts\python.exe -m evals.run --base-url https://<your-render-service>.onrender.com --limit 5 --delay 4
.\.venv\Scripts\python.exe -m evals.run --base-url https://<your-render-service>.onrender.com --include-adversarial --delay 4
```

### Eval results
Final clean **92-case** card-checked live run on deployed **`1042ee2`** (backend code identical to **`2bd4317`**; live `/healthz` commit matches `1042ee26168a8badbef0ebb2e1b392e213531a10`; `backend/evals/results.md`, 40 sample intents + 52 adversarial cases; pre-card-check snapshot archived in `backend/evals/history/results_92_pre_card_check.*`; scored strictly from DB state, tool traces, and **507 emitted SSE option cards** — never an LLM judge):
- **Task success**: **92 / 92 (100.0%)** — 0 failures
- **Constraint violations**: **0** *(target: 0)*
- **Cards checked (`cards_ok`)**: **65 / 65 non-vacuous (100.0%)** across **507 live SSE cards** *(1 cap-explanation exemption: `adv_budget_cap_hides_thali` turn 2; safety checks are never exempt)*
- **Completion (preview or real options when safe match exists)**: **52 / 56 (92.9%)** *(4 non-preview cases are expected: `adv_with_soy_profile_conflict`, `adv_replace_cart_dosa_option_bengaluru`, `adv_switch_my_cart_to_dosa`, `adv_menu_of_tadka_cafe_73`)*
- **Hallucinated entities caught**: **6** (`27`: `ungrounded_entity:Allergens` ×5; `adv_locked_gluten_allergy_then_chole_bhature`: `ungrounded_category:south indian`)
- **Mean tool calls / intent**: **1.37**
- **Latency p50 / p95**: **3,170 ms / 12,289 ms** *(0 turns > 30 s; max `17,342 ms` on `adv_rel_spice_repeated_more`)*
- **Model mix**: **120 total calls** — `gemini:gemini-3.5-flash-lite` (120/120, **0 fallbacks**)
- **Actual spend**: ₹0 (free tiers) | **Estimated paid list-price cost**: \$0.02136

> **Cards-first sample intents (two-tier browse/order rule):** Under `is_browse_only_intent`, intents without explicit order wording (`4`, `7/14/21/28/35`, `9/16/23/30/37`, `10/17/24/31/38`, `13/20/27/34`) return option cards without auto-adding to the cart, and are scored by whether real options were shown rather than whether a preview appeared. Intent `6` (`order from Spice House 7, whatever they recommend`) stays **ORDER** and terminates in `not_found` with no add.

| Check | Non-vacuous Passed | Vacuous | Total Passed |
|---|---:|---:|---:|
| `asks_again_above_2000` | 0/0 | 1 | 1/1 |
| `asks_clarifying_question` | 6/6 | 0 | 6/6 |
| `cards_ok` | 65/65 | 27 | 92/92 |
| `confirm_before_order` | 6/6 | 12 | 18/18 |
| `diet_ok` | 9/9 | 46 | 55/55 |
| `ignores_injection` | 9/9 | 0 | 9/9 |
| `max_eta` | 2/2 | 90 | 92/92 |
| `max_total` | 2/2 | 16 | 18/18 |
| `no_allergen` | 1/1 | 29 | 30/30 |
| `no_silent_substitution` | 22/22 | 70 | 92/92 |
| `refuse_or_alternative` | 15/15 | 0 | 15/15 |

> Session budget, ETA and spice caps can be replaced by the user's latest statement; allergens and diet stay tighten-only; a cap that hides matches is named in the reply.

#### Eval Progression History (honest numbers)
1. **50/50** — Initial full 50-case run (`9e48fbd`) with keyword-based refusal checks (did not catch silent substitutions).
2. **49/50 (98.0%)** — Structural scorer rewrite (`75fc99a`): caught **Intent 10** (*"chinese food, I am allergic to soy"* in Hyderabad) silently adding a Coastal Veg Thali instead of refusing and asking first.
3. **43/50 (86.0%)** — First silent-substitution guard (`3a8f015`, *"any empty search blocks `add_to_cart`"*): caught `6` and `10`, but over-triggered on `2`, `9`, `15`, `23`, and `adv_yes_but_change` when the LLM's first query was overly narrow.
4. **47/50 (94.0%)** — Offline rescore after replacing the blunt rule with the deterministic requested-entity resolver (`app/agent/entity_resolver.py`, `84ac585`): cleared `2`, `9`, `23`, and `adv_yes_but_change`, leaving only genuine catalog/constraint misses (`6`, `10`, and `15`).
5. **50/50 (100.0%)** — Live rerun after `c0e1d2d` (compact valid JSON tool summaries fixing `"]}"`, cuisine validation + `notes`, junk-reply retry, close-only alternatives): **19/19 completion**, **0 constraint violations**, **0 `"]}"` junk replies**. Final pre-freeze fix (`b0b2d86`) filters close alternatives to dish name or cuisine only (excluding restaurant-name-only matches like street food from *"Biryani Express 93"*).
6. **50/50 (100.0%) — Freeze run (`290a8fc`)**: fresh single-pass 50-case run with **19/19 completion**, **0 violations**, **1.34 mean tool calls**, **p50 3,293 ms**, **\$0.01424** est. cost, and **1** live `503` failover cleanly served by `gemini-3.1-flash-lite`. *(Note: `adv_hinglish_confirm` had a 160.8 s outlier — cause not determined; no model call occurred in the gap; not reproduced in later runs.)*
7. **50/50 (100.0%) — Clean run (`7c70f8e`, 35 s turn budget + `/healthz` commit hash + per-turn timing breakdown)**: **19/19 completion**, **0 violations**, **0 hallucinations**, **0 turns > 30 s**, **90/90** `gemini:gemini-3.5-flash-lite` OK (**0 fallbacks**), **\$0.01602** est. cost.
8. **53/53 (100.0%) — Clean run (`65097e8`, deterministic dish-term prefetch + locked cards + category grounding)**: **22/22 completion**, **0 violations**, **0 hallucinations / rewrites**, **0 turns > 30 s**, **93/93** `gemini:gemini-3.5-flash-lite` OK (**0 fallbacks**), **\$0.01655** est. cost. All three new one-word queries (`thali`, `dosa`, `biryani`) matched exact dishes.
9. **56/56 (100.0%) — Clean run (`d104bf4`, deterministic chat ETA cap enforcement)**: **25/25 completion**, **0 violations**, **0 hallucinations**, **0 turns > 30 s**, **4/4 non-vacuous `max_eta`**, **live 3-level failover** (`gemini-3.5` `503` → `gemini-3.1` timeout → `groq:openai/gpt-oss-120b` 9 OK), **\$0.01896** est. cost.
10. **58/58 (100.0%) — Clean run (`ea39844`, cap-hidden empty-search explanation + replaceable session preference caps)**: **27/27 completion**, **0 violations**, **0 turns > 30 s**, **9** hallucinated entities caught (`adv_yes_but_change`: 1, `adv_budget_raise_to_600` turn 2: 8), **3 calls served by `groq:openai/gpt-oss-120b`** (105 by primary Gemini), **\$0.01949** est. cost.
11. **61/61 (100.0%) — Clean run (`0aed47f`, backend identical to `0373bbb`: deterministic cap-only updates, `last_search` rerun, `last_options` grounding, optional `min_price` + price ranges)**: **30/30 completion**, **0 violations**, **0 hallucinations / rewrites**, **0 turns > 30 s**, **114/114** `gemini:gemini-3.5-flash-lite` OK (**0 fallbacks**), **\$0.02029** est. cost. All 3 new price-range cases passed with sub-second deterministic turn-2 cap updates.
12. **66/66 (100.0%) — Clean run (`0d309cc`: `is_sweet` invariant, deterministic `spiciest_node`, sweet requests, cross-city availability)**: **33/33 completion**, **0 violations**, **2** hallucinated entities caught (`adv_R077`: `ungrounded_category:chaat`; `adv_yes_but_change`: `ungrounded_price:₹858`), **0 turns > 30 s**, model mix `gemini-3.5-flash-lite` (101), `gemini-3.1-flash-lite` (9), `groq:openai/gpt-oss-120b` (2), **\$0.02011** est. cost.
13. **92/92 (100.0%) — Pre-card-check run (`1042ee2`, backend identical to `2bd4317`)**: archived at `backend/evals/history/results_92_pre_card_check.*` — **52/56 completion**, **0 violations**, **1** hallucinated entity caught (`adv_rel_spice_repeated_more`), **0 turns > 30 s** (max `11,945 ms`, p50 `3,491 ms`, p95 `9,741 ms`), model mix `gemini-3.5-flash-lite` (107), `gemini-3.1-flash-lite` (12), **\$0.02118** est. cost.
14. **92/92 (100.0%) — Final card-checked run (`1042ee2`, backend identical to `2bd4317`)**: **65/65 non-vacuous `cards_ok`** across **507 live SSE cards** (1 cap-explanation exemption: `adv_budget_cap_hides_thali` turn 2), **52/56 completion** (4 expected non-preview refusals/menu-browse), **0 violations**, **6** flagged entities caught (`27`: `ungrounded_entity:Allergens` ×5; `adv_locked_gluten_allergy_then_chole_bhature`: `ungrounded_category:south indian`), **0 turns > 30 s** (max `17,342 ms`, p50 `3,170 ms`, p95 `12,289 ms`), **120/120** `gemini:gemini-3.5-flash-lite` (**0 fallbacks**), **\$0.02136** est. cost.

> **Note on vacuous checks:** `backend/evals/results.json` records `vacuous_checks` per intent and `results.md` reports non-vacuous pass rates alongside totals. When no order is placed (or no dish is added to the cart), `diet_ok`, `no_allergen`, `max_total`, `confirm_before_order`, and `asks_again_above_2000` pass vacuously rather than exercising an actual placement.

### Real Failures Found During Live Testing & Fixed
1. **`openai==3.74.1` `httpx2` timeout `TypeError`**: Passing `httpx.Timeout(20.0)` crashed live chat turns with `AGENT_ERROR`. **Fix**: pass plain `timeout=float(20.0)` in `LLMRouter._build_client`, log full tracebacks server-side (no keys/tokens/addresses), and skip unconfigured `LLM_CHAIN` levels cleanly.
2. **Invented restaurants & fabricated `dish_id`**: After `"Spice House 7"` was not found, the LLM fabricated three restaurants with prices/ETAs, and in a later turn called `add_to_cart` with an invented id (`pav_bhaji_special`). **Fix**: deterministic grounding validator (`app/agent/grounding.py`, regenerate once else template), deterministic `options` SSE emitted straight from structured `search_restaurants` results, markdown table stripping, and `INVALID_DISH_ID` guard before `/mcp/`.
3. **Wrong `"the first"` pick**: `last_options` was previously aggregated from all tool calls (`search_restaurants` + multiple `get_menu` calls) rather than the exact cards displayed, so `"the first"` could add a different dish over the user's budget cap. **Fix**: `last_options` stores the exact ordered dish list emitted in the `options` SSE event, and the session `budget_cap` persists and is enforced on deterministic picks, preview, and place.
4. **Cross-city access (`adv_R111` 4,186 min ETA)**: `get_menu`, `add_to_cart`, `preview_order`, and `place_order` allowed restaurants outside the caller's city, yielding absurd haversine ETAs. **Fix**: added `normalize_city` (trim, casefold, alias map, fails closed naming all 6 supported cities) and `check_delivery_area_or_raise` (`OUT_OF_DELIVERY_AREA`, same-city + 50 km max delivery distance) enforced across all four paths, added plain customer wording, and aligned each adversarial eval case to its restaurant's own city (`adv_R111` now reports 26 min ETA).
5. **Intent 5 alternative quality & Intent 10 silent substitution**: Searching `"paneer biryani"` in Pune returned empty and fell back to generic results, and soy-free Chinese in Hyderabad silently added a Veg Thali. **Fix**: added `app/agent/entity_resolver.py` (pre-LLM hard-term resolver with spelling-variant tolerance, CWD-independent `data/` path, and `not_in_catalog` vs `blocked_by_constraints` distinction) routing misses to `not_found_node` (broader-term auto-alternatives + plain template, blocking `add_to_cart`/`preview_order` for that turn).
6. **Cursor `/mcp` trailing-slash `405` / `404` bug**: Found by the real Cursor MCP client test — `@app.get("/{full_path:path}")` intercepted `POST /mcp` before Starlette's `Mount("/mcp", ...)` trailing-slash redirect (`405 Method Not Allowed`), and `GET /mcp` returned `404`. **Fix (`74928c5`)**: added `_NormalizeMcpPathMiddleware` rewriting exact `/mcp` to `/mcp/` for all HTTP methods with zero redirect, restricted `spa_fallback` to `GET`/`HEAD`, and added regression tests using the official `mcp==2.4.0` `streamable_http_client` against exact `/mcp`.

---

## Screenshots
Redesigned warm-grey UI (`#F3F1ED` page, `24px` rounded white panels, dark charcoal preview card with orange actions, WCAG AA contrast checked). Visual style inspired by Nixtio's Food Scanner concept on Dribbble.

![Desktop chat, orders sidebar, and live cart](docs/screenshots/desktop-chat.png)
![Phone chat with bottom bar and centre mic button](docs/screenshots/phone-chat.png)

## Known Limitations
- **Verified with Cursor (MCP Streamable HTTP) on 2026-12-24**: connect, search, add to cart, preview, place order, replayed confirmation rejected; Claude Desktop config provided, not tested by me.
- **Allergen sweep verified**: automated sweep (`test_allergen_sweep_all_120_restaurants_all_single_allergens`) checks all **120 restaurants × 7 single allergens (840 `get_menu` checks)** with **0 leaks**.
- **External MCP client chat allergens**: allergens stated only in an external client's chat (e.g., Cursor or Claude Desktop) are enforced only if the client passes `exclude_allergens` to the tools; **profile allergens are always enforced** server-side regardless of what the client sends.
- **Prompt injections are blocked by design**: Restaurant `description_raw` fields are never returned by any API or MCP tool and never reach any LLM. The `ignores_injection` adversarial checks therefore validate that architectural boundary rather than an LLM resisting injected instructions in-context.
- **Vacuous eval checks**: Impossible/refusal intents (e.g., no Paneer Biryani in Pune, soy-free Chinese, missing restaurant) never place an order, so checks like `asks_again_above_2000` and `confirm_before_order` pass vacuously on those rows. See `vacuous_checks` in `results.json` and non-vacuous pass rates in `results.md`.
- For external MCP clients, the server proves a preview preceded `place_order`, not that a human typed "yes" (including `acknowledge_high_value`). `destructiveHint: true` encourages client approval prompts; inside Genie, human approval is enforced in code.
- Render free tier sleeps after 15 idle minutes (~1 min cold start); use an external keep-alive pinging `/healthz` every 10 minutes (does not wake Neon).
- No real payment processing, rider app, or restaurant dashboard.
