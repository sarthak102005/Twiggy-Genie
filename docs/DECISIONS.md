# Design Decisions Log

Short record of key engineering decisions and real failures found/fixed (for the live walkthrough).

## Phase 0
- **MCP SDK 2.x (`mcp==2.4.0`)**: Checked PyPI before writing any MCP code. The 2.x line replaced `FastMCP` with `MCPServer` (`mcp.server.mcpserver`). Pinned exact version to avoid mixing 1.x and 2.x APIs.
- **Single-origin Render deployment**: One FastAPI service serves `/api`, `/mcp`, SSE streams, and (in Phase 4) the built React app from `web/dist`. Avoids CORS preflights, cross-origin cookies, and SSE proxy buffering.
- **`/healthz` does not query Postgres**: Lets an external keep-alive monitor ping Render every 10 minutes without waking Neon, conserving Neon free-tier compute hours.
- **Local Python version**: Installed Python 3.13 locally for broad Windows binary wheel support; `render.yaml` pins `PYTHON_VERSION=3.12.8`. All code stays strictly Python 3.12+ compatible.
- **Untrusted dataset text**: `data/restaurants.json` contains prompt-injection payloads in some `description` fields. Stored only in `description_raw` (in Phase 1) and never returned by any API, MCP tool, or LLM context.

## Failures Found & Fixed
*(Updated as we build and run tests/evals.)*
