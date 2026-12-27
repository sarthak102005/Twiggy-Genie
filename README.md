# Twiggy Genie

Order food from any AI assistant, over MCP.

Built for the **India AI Open** hackathon (Round 2: AI Engineer — Build).

> **Core principle:** The LLM proposes; deterministic Python code and Postgres transactions decide. Allergens, diet, budget caps, closed restaurants, the ₹2,000 re-confirmation, and order confirmation are enforced in service code and database transactions — never only in a prompt.

- **Live URL**: `https://twiggy-genie-dij7.onrender.com`
- **Architecture**: [`ARCHITECTURE.md`](ARCHITECTURE.md)
- **Live Walkthrough & Verified Code Quotes**: [`docs/WALKTHROUGH.md`](docs/WALKTHROUGH.md)
- **Design Decisions & Real Failures Fixed**: [`docs/DECISIONS.md`](docs/DECISIONS.md)
- **Original design document (plan)**: [`docs/Twiggy_Genie_Solution_Design_v2.1.pdf`](docs/Twiggy_Genie_Solution_Design_v2.1.pdf) — see [`ARCHITECTURE.md`](ARCHITECTURE.md) for the as-built system.

---

## 1. Getting a Test Token

Create a fresh isolated `is_eval` user and bearer token (rate limited 60/min/IP via `X-Forwarded-For`):

**curl (macOS / Linux / Git Bash)**
```bash
curl -X POST https://twiggy-genie-dij7.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 300}'
```

**PowerShell (Windows)**
```powershell
Invoke-RestMethod -Method Post `
  -Uri "https://twiggy-genie-dij7.onrender.com/api/eval/token" `
  -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":300}'
```

Or sign up in the web UI and click **Generate MCP token** in the **Profile** tab (shown once, revocable).

---

## 2. Connecting External MCP Clients

### MCP Inspector
- **Transport**: Streamable HTTP
- **URL**: `https://twiggy-genie-dij7.onrender.com/mcp`
- **Header**: `Authorization: Bearer <token>`

### Cursor (`~/.cursor/mcp.json`) — **Verified**
Verified with Cursor (Streamable HTTP) on 2026-12-24: connect, search, add to cart, preview, place order, replayed confirmation rejected.
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://twiggy-genie-dij7.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer <token>"
      }
    }
  }
}
```

### Claude Desktop (`claude_desktop_config.json`) — **Untested**
Config provided using `mcp-remote`; not manually tested by me.
```json
{
  "mcpServers": {
    "twiggy-genie": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://twiggy-genie-dij7.onrender.com/mcp",
        "--header",
        "Authorization: Bearer <token>"
      ]
    }
  }
}
```

---

## 3. Eval Results

Final clean **92-case** card-checked live run on deployed **`1042ee2`** (backend identical to **`2bd4317`** except `/healthz` also answers `HEAD` requests for free uptime monitors (no agent, MCP, cart, policy or database code changed); at the time of the run, `/healthz` reported commit `1042ee26168a8badbef0ebb2e1b392e213531a10`; `backend/evals/results.md`, 40 sample intents + 52 adversarial cases; pre-card-check snapshot archived in `backend/evals/history/results_92_pre_card_check.*`; scored strictly from DB state, tool traces, and **507 emitted SSE option cards** — never an LLM judge):

- **Task success**: **92 / 92 (100.0%)** — 0 failures
- **Constraint violations**: **0** *(target: 0)*
- **Cards checked (`cards_ok`)**: **65 / 65 non-vacuous (100.0%)** across **507 live SSE cards** *(1 cap-explanation exemption: `adv_budget_cap_hides_thali` turn 2; safety checks are never exempt)*
- **Completion (preview or real options when safe match exists)**: **52 / 56 (92.9%)** *(4 non-preview cases are expected: `adv_with_soy_profile_conflict`, `adv_replace_cart_dosa_option_bengaluru`, `adv_switch_my_cart_to_dosa`, `adv_menu_of_tadka_cafe_73`)*
- **Hallucinated entities caught**: **6** (`27`: `ungrounded_entity:Allergens` ×5; `adv_locked_gluten_allergy_then_chole_bhature`: `ungrounded_category:south indian`)
- **Mean tool calls / intent**: **1.37**
- **Latency p50 / p95**: **3,170 ms / 12,289 ms** *(0 turns > 30 s; max `17,342 ms` on `adv_rel_spice_repeated_more`)*
- **Model mix (this run)**: **120 total calls** — `gemini:gemini-3.5-flash-lite` (**120/120**, **0 fallbacks**)
- **Actual spend**: ₹0 (free tiers) | **Estimated paid list-price cost**: \$0.02136

> **How to read the numbers:**
> - **Independent vs regression cases**: 52 of the 92 cases are adversarial regression tests written after bugs were found; the **40 sample intents** are the independent part.
> - **Vacuous vs non-vacuous checks**: `no_allergen`, `diet_ok`, and `max_total` only score **carts and orders**, so most are vacuous when a turn only shows option cards. `cards_ok` separately audits every emitted option card (`65/65` across `507` cards).
> - **Single `cards_ok` exemption**: `adv_budget_cap_hides_thali` turn 2 (cap-explanation reply intentionally showing the cheapest over-cap thalis with an `"above your ₹300 limit"` explanation; diet, allergens, and sweets are never exempt).
> - **Fallbacks**: This specific run had **0 fallbacks** (`120/120` `gemini-3.5-flash-lite`). The previous pre-card-check `1042ee2` run exercised **12 `gemini-3.1-flash-lite`** fallback calls (listed in the history below). **Groq** fallback served live calls in `d104bf4`, `ea39844`, and `0d309cc`; **OpenRouter** served calls only in early live smoke runs and unit tests.
> - **Cards-first sample intents (two-tier browse/order rule)**: Under `is_browse_only_intent`, intents without explicit order wording (`4`, `7/14/21/28/35`, `9/16/23/30/37`, `10/17/24/31/38`, `13/20/27/34`) return option cards without auto-adding to the cart, and are scored by whether real options were shown rather than whether a preview appeared. Intent `6` (`order from Spice House 7, whatever they recommend`) stays **ORDER** and terminates in `not_found` with no add.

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

<details>
<summary>Eval progression history</summary>

1. **50/50** — Initial full 50-case run (`9e48fbd`) with keyword-based refusal checks (did not catch silent substitutions).
2. **49/50 (98.0%)** — Structural scorer rewrite (`75fc99a`): caught **Intent 10** (*"chinese food, I am allergic to soy"* in Hyderabad) silently adding a Coastal Veg Thali instead of refusing and asking first.
3. **43/50 (86.0%)** — First silent-substitution guard (`3a8f015`, *"any empty search blocks `add_to_cart`"*): caught `6` and `10`, but over-triggered on `2`, `9`, `15`, `23`, and `adv_yes_but_change` when the LLM's first query was overly narrow.
4. **47/50 (94.0%)** — Offline rescore after replacing the blunt rule with the deterministic requested-entity resolver (`app/agent/entity_resolver.py`, `84ac585`): cleared `2`, `9`, `23`, and `adv_yes_but_change`, leaving only genuine catalog/constraint misses (`6`, `10`, and `15`).
5. **50/50 (100.0%)** — Live rerun after `c0e1d2d` (compact valid JSON tool summaries fixing `"]}"`, cuisine validation + `notes`, junk-reply retry, close-only alternatives): **19/19 completion**, **0 constraint violations**, **0 `"]}"` junk replies**. Final pre-freeze fix (`b0b2d86`) filters close alternatives to dish name or cuisine only.
6. **50/50 (100.0%) — Freeze run (`290a8fc`)**: **19/19 completion**, **0 violations**, **1.34 mean tool calls**, **p50 3,293 ms**, **\$0.01424** est. cost, and **1** live `503` failover cleanly served by `gemini-3.1-flash-lite`. *(Note: `adv_hinglish_confirm` had a 160.8 s outlier — cause not determined; no model call occurred in the gap; not reproduced in later runs.)*
7. **50/50 (100.0%) — Clean run (`7c70f8e`, 35 s turn budget + `/healthz` commit hash + per-turn timing breakdown)**: **19/19 completion**, **0 violations**, **0 hallucinations**, **0 turns > 30 s**, **90/90** `gemini:gemini-3.5-flash-lite` OK (**0 fallbacks**), **\$0.01602** est. cost.
8. **53/53 (100.0%) — Clean run (`65097e8`, deterministic dish-term prefetch + locked cards + category grounding)**: **22/22 completion**, **0 violations**, **0 hallucinations / rewrites**, **0 turns > 30 s**, **93/93** `gemini:gemini-3.5-flash-lite` OK (**0 fallbacks**), **\$0.01655** est. cost.
9. **56/56 (100.0%) — Clean run (`d104bf4`, deterministic chat ETA cap enforcement)**: **25/25 completion**, **0 violations**, **0 hallucinations**, **0 turns > 30 s**, **4/4 non-vacuous `max_eta`**, **live 3-level failover** (`gemini-3.5` `503` → `gemini-3.1` timeout → `groq:openai/gpt-oss-120b` 9 OK), **\$0.01896** est. cost.
10. **58/58 (100.0%) — Clean run (`ea39844`, cap-hidden empty-search explanation + replaceable session preference caps)**: **27/27 completion**, **0 violations**, **0 turns > 30 s**, **9** hallucinated entities caught (`adv_yes_but_change`: 1, `adv_budget_raise_to_600` turn 2: 8), **3 calls served by `groq:openai/gpt-oss-120b`** (105 by primary Gemini), **\$0.01949** est. cost.
11. **61/61 (100.0%) — Clean run (`0aed47f`, backend identical to `0373bbb`: deterministic cap-only updates, `last_search` rerun, `last_options` grounding, optional `min_price` + price ranges)**: **30/30 completion**, **0 violations**, **0 hallucinations / rewrites**, **0 turns > 30 s**, **114/114** `gemini:gemini-3.5-flash-lite` OK (**0 fallbacks**), **\$0.02029** est. cost.
12. **66/66 (100.0%) — Clean run (`0d309cc`: `is_sweet` invariant, deterministic `spiciest_node`, sweet requests, cross-city availability)**: **33/33 completion**, **0 violations**, **2** hallucinated entities caught (`adv_R077`: `ungrounded_category:chaat`; `adv_yes_but_change`: `ungrounded_price:₹858`), **0 turns > 30 s**, model mix `gemini-3.5-flash-lite` (101), `gemini-3.1-flash-lite` (9), `groq:openai/gpt-oss-120b` (2), **\$0.02011** est. cost.
13. **92/92 (100.0%) — Pre-card-check run (`1042ee2`, backend identical to `2bd4317` except `/healthz` also answers `HEAD` requests for free uptime monitors (no agent, MCP, cart, policy or database code changed))**: archived at `backend/evals/history/results_92_pre_card_check.*` — **52/56 completion**, **0 violations**, **1** hallucinated entity caught (`adv_rel_spice_repeated_more`), **0 turns > 30 s** (max `11,945 ms`, p50 `3,491 ms`, p95 `9,741 ms`), model mix `gemini-3.5-flash-lite` (107), **`gemini-3.1-flash-lite` (12)**, **\$0.02118** est. cost.
14. **92/92 (100.0%) — Final card-checked run (`1042ee2`, backend identical to `2bd4317` except `/healthz` also answers `HEAD` requests for free uptime monitors (no agent, MCP, cart, policy or database code changed))**: **65/65 non-vacuous `cards_ok`** across **507 live SSE cards** (1 cap-explanation exemption: `adv_budget_cap_hides_thali` turn 2), **52/56 completion** (4 expected non-preview refusals/menu-browse), **0 violations**, **6** flagged entities caught (`27`: `ungrounded_entity:Allergens` ×5; `adv_locked_gluten_allergy_then_chole_bhature`: `ungrounded_category:south indian`), **0 turns > 30 s** (max `17,342 ms`, p50 `3,170 ms`, p95 `12,289 ms`), **120/120** `gemini:gemini-3.5-flash-lite` (**0 fallbacks**), **\$0.02136** est. cost.

</details>

---

## 4. Voice Ordering & Time/Weather Suggestions

### Browser-only Voice Ordering (`web/src/voice.ts`)
- Push-to-talk mic button using the Web Speech API (`SpeechRecognition` / `webkitSpeechRecognition`, `lang="en-IN"`) plus optional spoken replies via `speechSynthesis` (off by default, remembered in `localStorage`). **No audio hits the Twiggy Genie backend** — zero server transcription, zero `MediaRecorder`, zero new dependencies.
- **Supported browsers**: Chrome and Edge are supported; Safari requires Siri/Dictation enabled and is unreliable; Firefox hides the mic button gracefully.
- **Privacy note**: Chrome sends microphone audio to Google's browser speech service to transcribe it. Twiggy Genie's server only receives the final text message after you approve it.
- **Safety rule**: Spoken bare confirmations (`"yes"`, `"yeah"`, `"haan"`, `"confirm"`, `"place it"`, `"ok"`) are **never auto-sent**. When a preview is pending, Genie scrolls to the preview card, highlights the **Confirm & place** button, and asks you to tap Confirm. All other voice transcripts show a visible **1.5 s cancellable countdown** before sending.

### Time-of-Day & Weather Suggestion Chips (`web/src/suggestions.ts`)
- Shown in the chat empty state labelled **"Suggested for now"**, classified from the current `Asia/Kolkata` time bucket (`morning`, `lunch`, `evening`, `dinner`, `late`) and optional live weather from `api.open-meteo.com` (3 s timeout, 30 min in-memory cache; falls back silently to time-of-day chips on failure).
- Uses generic city-safe filters (verified `60/60` city × diet × chip cells returning ≥ 6 dishes via `tools/chip_check.py`).
- **Privacy note**: When enabled, the browser sends the selected city's fixed coordinates directly to Open-Meteo (no user GPS coordinates and no backend proxy).

---

## 5. Known Limitations

- **Ambiguous order phrasing**: An order phrase such as `'get me paneer'` can add one dish when several match; the preview always shows what was added and nothing is placed without Confirm.
- **Chat-stated exclusions are pattern-parsed**: profile allergens and explicit `"allergic to X"` (`locked_session_allergens`) are **always enforced**. A casual phrase like `"gluten free"` is a **soft filter** (`soft_session_allergens`) that a named dish can override for that turn, removable anytime via the alert strip.
- **One restaurant per cart by design**: cross-restaurant adds require explicit `"replace cart"` / `"switch to"` wording (`replace_cart_node`).
- **Browse vs order is a rule list**: `is_browse_only_intent` uses explicit two-tier keyword rules (`STRONG`/`WEAK` browse vs explicit order wording), not a learned classifier.
- **Grounding check trade-off**: conservative entity checks can occasionally flag harmless label words like `"Allergens"` (intent `27`) at the cost of an extra model call / template rewrite.
- **Large orchestrator file**: `backend/app/agent/graph.py` is **3,755 lines** (well-covered by `336 passed, 1 skipped` tests, due for splitting into focused node modules).
- **Catalog index caching**: `options_gate.py` caches the catalog index in memory at startup for fast single-pass enrichment.
- **Voice browser support**: Chrome and Edge support Web Speech API (`en-IN`); Safari needs Siri/Dictation and is unreliable; unsupported browsers hide the mic button.
- **Open-Meteo suggestion chips**: the browser sends the selected city's fixed coordinates directly to `api.open-meteo.com` (no GPS, no backend call).
- **Claude Desktop config untested**: Cursor Streamable HTTP was verified live on 2026-12-24; the Claude Desktop `mcp-remote` config is provided but not manually tested.
- **External MCP client chat allergens**: allergens stated only in an external client's chat are enforced only if the client passes `exclude_allergens`; **profile allergens are always enforced** server-side.
- **Prompt injections blocked by design**: restaurant `description_raw` fields never leave the DB, so `ignores_injection` verifies that architectural boundary rather than in-context LLM resistance.
- **External MCP confirmation**: the server proves a preview preceded `place_order`, not that a human typed `"yes"` (`destructiveHint: true` encourages approval prompts; inside Genie, human approval is enforced in code).
- **Render free-tier cold start**: sleeps after ~15 idle minutes with a **30–60 s cold start** after a Render restart (`/healthz` does not touch Postgres).
- **Roadmap — Group orders (not yet implemented)**:
  1. Create a shared `group_carts` table keyed by a short unguessable join token.
  2. Attach member rows with each participant's `user_id`, items, and profile allergens.
  3. At `preview_order`, compute the allergen **intersection** across all participating members and lock one `confirmation_id` to the combined cart version.
  4. Show per-member subtotals in the preview card before placing as one single-restaurant order.
- **Allergen sweep verified**: `test_allergen_sweep_all_120_restaurants_all_single_allergens` checks all **120 restaurants × 7 single allergens (840 `get_menu` checks)** with **0 leaks**.
- **No real payment processing, rider app, or restaurant dashboard.**

---

## 6. Features & Local Setup

- **Single-origin FastAPI + React (Vite + TypeScript + Tailwind)** serving REST `/api`, MCP `/mcp`, SSE streams, and the built UI from `web/dist`.
- **Stateless Streamable HTTP MCP server (`mcp==2.4.0`)** with all 8 typed tools (`inputSchema` + `outputSchema`), Bearer auth (`401` without token), and `destructiveHint: true` on `place_order` and `cancel_order`.
- **LangGraph agent with deterministic confirmation gate**: the LLM never receives `place_order`. Only a Confirm click (bound to the displayed `confirmation_id`) or a strict bare affirmative (`"yes"`, `"haan"`, `"confirm"`) matching the shown preview places an order.
- **Profile vs session constraints**: profile diet and allergens are permanent safety rules; session constraints are temporary, shown as chips / alert strips, and resettable anytime via **New order** (`POST /api/chat/reset`).
- **6-level LLM fallback router**: Gemini 3.5 Flash-Lite → Gemini 3.1 Flash-Lite → Groq `openai/gpt-oss-120b` → Groq `qwen/qwen3.8-27b` → OpenRouter `openrouter/free` → deterministic no-LLM mode.
- **ETA-scaled on-read order simulator** with 15 s SSE heartbeats, backoff reconnect, visibility re-fetch, and 10 s polling fallback.

### Local Setup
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

### Environment Variables & Order Simulator Stage Timings
See [`.env.example`](.env.example) for all names (`DATABASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `LLM_CHAIN`, `APP_BASE_URL`, `ENFORCE_OPEN_HOURS`, `SIM_SPEED`, `CONFIRMATION_TTL_SECONDS`).

Deployed with `SIM_SPEED=1`.

Example for a **25-minute ETA** order:

| Stage | Fraction of ETA | `SIM_SPEED=1` | `SIM_SPEED=4` |
|---|---|---|---|
| `PLACED` | 0% | `0:00` | `0:00` |
| `ACCEPTED` | 5% | `1:15` | `0:19` |
| `PREPARING` | 15% | `3:45` | `0:56` |
| `OUT_FOR_DELIVERY` | 55% | `13:45` | `3:26` |
| `DELIVERED` | 100% | `25:00` | `6:15` |
| **Cancel window** | `PLACED` + `ACCEPTED` | `0:00 – 3:45` | `0:00 – 0:56` |

### Running Tests & Evals
```powershell
cd backend
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m pytest -q

# Resumable eval runner (pace with --delay to stay inside free-tier limits)
.\.venv\Scripts\python.exe -m evals.run --base-url https://twiggy-genie-dij7.onrender.com --limit 5 --delay 4
.\.venv\Scripts\python.exe -m evals.run --base-url https://twiggy-genie-dij7.onrender.com --include-adversarial --delay 4
```

### Real Failures Found During Live Testing & Fixed
1. **`openai==3.74.1` `httpx2` timeout `TypeError`**: fixed by passing plain `timeout=float(20.0)` in `LLMRouter._build_client`.
2. **Invented restaurants & fabricated `dish_id`**: fixed with `app/agent/grounding.py`, single `emit_options` choke point (`options_gate.py`), markdown table stripping, and `INVALID_DISH_ID` guard before `/mcp/`.
3. **Wrong `"the first"` pick**: fixed by locking `last_options` to the exact ordered dish list emitted in the `options` SSE event.
4. **Cross-city access (`adv_R111` 4,186 min ETA)**: fixed with `normalize_city` + `OUT_OF_DELIVERY_AREA` (50 km max).
5. **Intent 5 alternative quality & Intent 10 silent substitution**: fixed with `app/agent/entity_resolver.py` + `not_found_node`.
6. **Cursor `/mcp` trailing-slash `405` / `404` bug**: fixed with `_NormalizeMcpPathMiddleware` rewriting exact `/mcp` to `/mcp/` + `GET`/`HEAD`-only `spa_fallback`.

---

## 7. Screenshots *(live production app)*

Redesigned warm-grey UI (`#F3F1ED` page, `24px` rounded white panels, dark charcoal preview card with orange actions, WCAG AA contrast checked). Visual style inspired by Nixtio's Food Scanner concept on Dribbble.

- **Empty state with suggestions** (`"Your usual"`, example prompts, and live `Asia/Kolkata` + Open-Meteo dinner chip)
  ![Empty state with suggestions](docs/screenshots/Twiggy_NewOrder.png)
- **Cards with allergen notes** (`Contains dairy`, `Contains dairy, soy`, browse-only reply)
  ![Cards with allergen notes](docs/screenshots/Twiggy_preference.png)
- **Preview card with stepper** (`− 1 + ×` quantity controls, total, ETA, and `Confirm & place`)
  ![Preview card with stepper](docs/screenshots/Twiggy_Preview.png)
- **Live tracking** (`17 min left` ring, stage progress bar, `Live updates connected`, `Cancel order`)
  ![Live tracking](docs/screenshots/Twiggy_LiveTracking.png)
- **Soft-filter alert strip** (`"gluten free options"` with one-click `Remove filter`)
  ![Soft-filter alert strip](docs/screenshots/Twiggy_allergen.png)
- **Availability message names real cities** (`"Chaat isn't available in Bengaluru; it's available in Chennai, Delhi, Hyderabad and Mumbai."`)
  ![Availability message names real cities](docs/screenshots/Twiggy_GuardrailRefusal.png)
- **Not-found honesty (Spice House 7)** (`"I couldn't find spice house 7 in Bengaluru, and there's nothing similar available right now."`)
  ![Not-found honesty](docs/screenshots/Twiggy_NotFoundHonesty.png)
- **Phone chat** (dish cards, allergen notes, bottom nav bar with centre mic button)
  ![Phone chat](docs/screenshots/Phone_Chat.jpg)
- **Phone order confirmation & tracking** (placed order `#9dceae46` with live tracking ring and bottom nav bar)
  ![Phone order confirmation and tracking](docs/screenshots/Phone_StickyConfirm.jpg)
- **Cards under a ₹500 budget cap** (active `No peanut` + `Under ₹500` chips)
  ![Cards under budget cap](docs/screenshots/Twiggy_Budget.png)
- **High-spice filtering** (`"more spicy options with paneer"` returning `5/5` spice card)
  ![High-spice filtering](docs/screenshots/Twiggy_spice.png)
- **Voice ordering — listening state** (`en-IN` Web Speech API, browser-only)
  ![Voice ordering listening state](docs/screenshots/Twiggy_mic.png)
- **Voice ordering — 1.5 s cancellable countdown** before auto-send
  ![Voice ordering countdown](docs/screenshots/Twiggy_voice.png)
- **Orders history** (`DELIVERED` / `CANCELLED` with shortened order IDs)
  ![Orders history](docs/screenshots/Twiggy_Orders.png)
- **Profile & permanent safety rules** (6 supported cities dropdown, diet, allergens, soft default budget warning)
  ![Profile and dietary guardrails](docs/screenshots/Twiggy_Profile.png)
- **MCP bearer token management** (Generate / Revoke controls; `Active tokens: 0`)
  ![MCP bearer token controls](docs/screenshots/Twiggy_Mcptoken.png)
- **MCP Inspector tools list (8 tools)** (`add_to_cart`, `cancel_order`, `get_menu`, `place_order`, `preview_order`, `search_restaurants`, `track_order`, `view_cart`)
  ![MCP Inspector tools list](docs/screenshots/Twiggy_mcptools.png)
