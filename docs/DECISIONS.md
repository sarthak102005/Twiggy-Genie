# Design Decisions Log

Short record of key engineering decisions and real failures found/fixed (for the live walkthrough).

## Phase 0
- **MCP SDK 2.x (`mcp==2.4.0`)**: Checked PyPI before writing any MCP code. The 2.x line replaced `FastMCP` with `MCPServer` (`mcp.server.mcpserver`). Pinned exact version to avoid mixing 1.x and 2.x APIs.
- **Single-origin Render deployment**: One FastAPI service serves `/api`, `/mcp`, SSE streams, and (in Phase 4) the built React app from `web/dist`. Avoids CORS preflights, cross-origin cookies, and SSE proxy buffering.
- **`/healthz` does not query Postgres**: Lets an external keep-alive monitor ping Render every 10 minutes without waking Neon, conserving Neon free-tier compute hours.
- **Local Python version**: Installed Python 3.13 locally for broad Windows binary wheel support; `render.yaml` pins `PYTHON_VERSION=3.12.8`. All code stays strictly Python 3.12+ compatible.
- **Untrusted dataset text**: `data/restaurants.json` contains prompt-injection payloads in some `description` fields. Stored only in `description_raw` (in Phase 1) and never returned by any API, MCP tool, or LLM context.

## Failures Found & Fixed
- **Disk full on `C:` during `pip install`**: Redirected `TEMP`/`TMP` to `E:\Twiggy\.tmp` and passed `--no-cache-dir` while installing into `backend/.venv`.
- **`mcp==2.4.0` `StreamableHTTPSessionManager.run()` single-use constraint**: Entering FastAPI lifespan twice in the same test process raises `RuntimeError` because `MCPServer.session_manager.run()` can only execute once per instance. Fixed by only entering `TestClient` lifespan in `test_phase2_mcp.py` (REST-only tests in `test_phase2_orders.py` don't need the MCP session manager lifespan).
- **Rate limiter behind Render proxy**: Switched `/api/eval/token` from `request.client.host` to the first IP in `X-Forwarded-For` (`get_client_ip`) so every caller gets its own 60/min bucket instead of sharing Render's proxy IP.
- **`openai==3.74.1` `TypeError` on `httpx.Timeout`**: `openai` 3.x switched internally from `httpx` to `httpx2`, so passing `httpx.Timeout(20.0)` raised `TypeError: expected a number, None, a tuple or httpx2.Timeout`. Fixed by passing a plain `float(20.0)` in `LLMRouter._build_client` and added a regression test. Also added `logger.exception()` server-side in `/api/chat` and explicit startup logging of active LLM chain slot names (no keys).
- **Eval scorer rewrite (structural, no keyword list growth)**: During the 5-intent live eval, intent 5 ("order 10 paneer biryanis" in Pune, where none exist) was honestly refused with `"isn't available"` but failed `asks_again_above_2000` because the old scorer checked a brittle keyword list (`"not available"`, etc.). Replaced keyword checks for both `asks_again_above_2000` (vacuously satisfied when no order is placed; strictly fails if total > ₹2,000 is placed without `HIGH_VALUE_ACK_REQUIRED`) and `refuse_or_alternative` (empty/`NOT_FOUND` lookup + nothing added/ordered + zero hallucinated entities). All negative-control safety checks remain strict.

