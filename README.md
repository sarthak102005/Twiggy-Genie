# Twiggy Genie

Order food from any AI assistant, over MCP.

Built for the **India AI Open** hackathon (Round 2: AI Engineer — Build).

> **Core principle:** The LLM proposes; deterministic Python code and Postgres transactions decide. Allergens, diet, budget caps, closed restaurants, the ₹2,000 re-confirmation, and order confirmation are enforced in service code and database transactions — never only in a prompt.

- **Live URL**: `https://<your-render-service>.onrender.com` *(replace with your exact Render URL)*
- **Architecture**: [`ARCHITECTURE.md`](ARCHITECTURE.md)
- **Design Decisions & Real Failures Fixed**: [`docs/DECISIONS.md`](docs/DECISIONS.md)
- **Solution Design**: [`docs/Twiggy_Genie_Solution_Design_v2.1.pdf`](docs/Twiggy_Genie_Solution_Design_v2.1.pdf)

---

## Features
- **Single-origin FastAPI + React (Vite + TypeScript + Tailwind)** serving REST `/api`, MCP `/mcp`, SSE streams, and the built UI from `web/dist`.
- **Stateless Streamable HTTP MCP server (`mcp==2.4.0`)** with all 8 typed tools (`inputSchema` + `outputSchema`), Bearer auth (`401` without token), and `destructiveHint: true` on `place_order` and `cancel_order`.
- **LangGraph agent with deterministic confirmation gate**: the LLM never receives `place_order`. Only a Confirm click (bound to the displayed `confirmation_id`) or a strict bare affirmative (`"yes"`, `"haan"`, `"confirm"`) matching the shown preview places an order.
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
Run `python -m evals.run` against the deployed service after updating `LLM_CHAIN` to populate `backend/evals/results.md` and `backend/evals/results.json`. Paste the honest numbers (including failures) here before submitting.

### Example Real Failure & Fix (for the Walkthrough)
- **Failure**: After `"Spice House 7"` was not found, the LLM invented three fake restaurants (*The Paneer Palace*, *Veg Delight Café*, *Royal Veg Kitchen*) with fabricated prices/ETAs. In a later run, `add_to_cart` received an invented `dish_id` (`pav_bhaji_special`).
- **Fix (in code, not just prompt)**: Added a deterministic grounding validator (`app/agent/grounding.py`) that rejects ungrounded entities/prices/ETAs (regenerate once, else template reply), emitted `options` SSE deterministically from structured `search_restaurants` results, and blocked any `dish_id` not in allowed session options with `INVALID_DISH_ID` before it can reach `/mcp/`.

---

## Known Limitations
- For external MCP clients, the server proves a preview preceded `place_order`, not that a human typed "yes" (including `acknowledge_high_value`). `destructiveHint: true` encourages client approval prompts; inside Genie, human approval is enforced in code.
- Gemini 3.x OpenAI-compat thinking models return HTTP `400` on tool-result replay without proprietary `thought_signature`; the router automatically fails over to Groq (`openai/gpt-oss-120b`) or OpenRouter (`openrouter/free`).
- Render free tier sleeps after 15 idle minutes (~1 min cold start); use an external keep-alive pinging `/healthz` every 10 minutes (does not wake Neon).
- No real payment processing, rider app, or restaurant dashboard.
