# Twiggy Genie

Order food from any AI assistant, over MCP.

Built for the **India AI Open** hackathon (Round 2: AI Engineer — Build).

> **Core principle:** The LLM proposes; deterministic Python code and Postgres transactions decide. Allergens, diet, budget caps, closed restaurants, the ₹2,000 re-confirmation, and order confirmation are enforced in service code and database transactions — never only in a prompt.

## Status
- [x] Phase 0: Repo skeleton, Render blueprint, `/healthz`, MCP SDK 2.4.0 verified
- [x] Phase 1: Database schema, seed (120 restaurants, 3,000 dishes), auth, eval token, search, cart
- [x] Phase 2: `policy.py`, confirmation protocol, order simulator, `/mcp` server (8 typed tools)
- [x] Phase 3: LLM fallback router & LangGraph agent with deterministic confirmation gate
- [ ] Phase 4: React UI, SSE streaming, tool trace, live cart, order tracking
- [ ] Phase 5: Evals, fixes, final README & `ARCHITECTURE.md`
- [ ] Phase 6: Bonus features (Hinglish, preference memory, time/weather, group orders, voice)

## Local Setup (Phase 0)

```powershell
cd backend
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Verify:
- `GET http://localhost:8000/healthz` -> `{"status": "ok", "service": "twiggy-genie"}` (does not query DB)
- `GET http://localhost:8000/api/status` -> reports DB connectivity

## Environment Variables
Copy `.env.example` to `.env` (never commit `.env`). See `.env.example` for descriptions.

## Docs
- Solution design: [`docs/Twiggy_Genie_Solution_Design_v2.1.pdf`](docs/Twiggy_Genie_Solution_Design_v2.1.pdf)
- Decisions & failures log: [`docs/DECISIONS.md`](docs/DECISIONS.md)
