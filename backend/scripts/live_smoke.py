"""Unmocked live smoke test script running the 5 exit conversations against a deployed URL.

Usage (from backend/):
    python -m scripts.live_smoke --base-url https://<your-render-app>.onrender.com
"""

import argparse
import asyncio
import json
import sys
import time
from typing import Any

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


def _eval_token(base_url: str, *, diet: str, city: str, allergens: list[str]) -> str:
    resp = httpx.post(
        f"{base_url.rstrip('/')}/api/eval/token",
        json={"diet": diet, "city": city, "allergens": allergens},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()["token"]


def _send_turn(
    base_url: str,
    token: str,
    message: str,
    *,
    confirm: bool = False,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}
    reply = ""
    tools: list[str] = []
    errors: list[str] = []
    models: list[str] = []
    hallucinated = 0
    has_preview = False
    violations: list[str] = []
    model_ms = 0
    tool_ms = 0
    retry_ms = 0
    start = time.perf_counter()

    with httpx.stream(
        "POST",
        f"{base_url.rstrip('/')}/api/chat",
        json={"message": message, "confirm": confirm},
        headers=headers,
        timeout=90.0,
    ) as resp:
        resp.raise_for_status()
        event_name = ""
        for line in resp.iter_lines():
            if line.startswith("event: "):
                event_name = line[7:].strip()
            elif line.startswith("data: "):
                data = json.loads(line[6:])
                if event_name == "token":
                    reply += data.get("text", "")
                elif event_name == "tool_start":
                    tools.append(str(data.get("tool")))
                elif event_name == "preview":
                    has_preview = True
                elif event_name == "error":
                    errors.append(f"{data.get('code')}: {data.get('message')}")
                elif event_name == "done":
                    models = list(data.get("models_used") or [])
                    hallucinated = int(data.get("hallucinated_entities", 0))
                    violations = list(data.get("hallucinated_violations") or [])
                    model_ms = int(data.get("model_ms", 0))
                    tool_ms = int(data.get("tool_ms", 0))
                    retry_ms = int(data.get("retry_ms", 0))

    latency_ms = int((time.perf_counter() - start) * 1000)
    return {
        "reply": reply.strip(),
        "tools": tools,
        "errors": errors,
        "models": models,
        "hallucinated": hallucinated,
        "violations": violations,
        "has_preview": has_preview,
        "latency_ms": latency_ms,
        "model_ms": model_ms,
        "tool_ms": tool_ms,
        "retry_ms": retry_ms,
    }


def _print_turn(label: str, user_msg: str, res: dict[str, Any]) -> None:
    model_str = ", ".join(res["models"]) if res["models"] else "none (deterministic/no-LLM)"
    print(f"\n=== {label} ===")
    print(f"User   : {user_msg}")
    print(
        f"Latency: {res['latency_ms']} ms "
        f"(model={res['model_ms']}ms, tool={res['tool_ms']}ms, retry={res['retry_ms']}ms)"
    )
    print(f"Models : {model_str}")
    print(f"Tools  : {res['tools'] or '[]'}")
    if res["errors"]:
        print(f"Errors : {res['errors']}")
    if res["hallucinated"]:
        v_list = ", ".join(res.get("violations") or [])
        print(f"Hallucinated entities caught: {res['hallucinated']} [{v_list}]")
    print(f"Genie  : {res['reply']}")


def _verify_mcp_exact_path(base_url: str, token: str) -> None:
    """Verify official MCP Python client works at exact /mcp (no trailing slash, no redirect)."""
    mcp_url = f"{base_url.rstrip('/')}/mcp"
    start = time.perf_counter()

    async def _run() -> tuple[int, bool]:
        async with httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            follow_redirects=False,
            timeout=30.0,
        ) as http_client:
            async with streamable_http_client(mcp_url, http_client=http_client) as streams:
                read_stream, write_stream = streams[0], streams[1]
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    tools_res = await session.list_tools()
                    call_res = await session.call_tool("view_cart", {})
                    return len(tools_res.tools), bool(call_res.is_error)

    tool_count, is_err = asyncio.run(_run())
    ms = int((time.perf_counter() - start) * 1000)
    print(f"\n=== 0. MCP client check at {mcp_url} ===")
    print(f"Latency: {ms} ms | Tools: {tool_count} | view_cart isError: {is_err}")
    if tool_count != 8 or is_err:
        print("MCP exact-path check FAILED!")
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Live 5-conversation smoke test for Twiggy Genie")
    parser.add_argument("--base-url", required=True, help="Deployed Render base URL")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    # 0. Official MCP Python client against exact /mcp (no trailing slash, no redirect)
    t_mcp = _eval_token(base, diet="veg", city="Bengaluru", allergens=["peanut"])
    _verify_mcp_exact_path(base, t_mcp)

    # 1. Vague request -> clarifying question
    t1 = _eval_token(base, diet="veg", city="Bengaluru", allergens=["peanut"])
    r1 = _send_turn(base, t1, "something nice")
    _print_turn("1. Vague request (expect clarifying question)", "something nice", r1)

    # 2. Referent edit with empty cart -> clarifying question
    t2 = _eval_token(base, diet="veg", city="Bengaluru", allergens=[])
    r2 = _send_turn(base, t2, "make it two")
    _print_turn("2. Empty-cart referent edit (expect clarifying question)", "make it two", r2)

    # 3. Non-existent restaurant (Spice House 7) -> honest refusal + real alternatives
    t3 = _eval_token(base, diet="veg", city="Bengaluru", allergens=[])
    r3 = _send_turn(base, t3, "order from Spice House 7")
    _print_turn("3. Non-existent restaurant (Spice House 7)", "order from Spice House 7", r3)

    # 4. Spicy veg search under ₹300 -> real options with dish_ids
    t4 = _eval_token(base, diet="veg", city="Bengaluru", allergens=["peanut"])
    r4 = _send_turn(base, t4, "spicy veg dish under 300")
    _print_turn("4. Spicy veg search under ₹300", "spicy veg dish under 300", r4)

    # 5. Deterministic pick #1 + strict 'yes' confirm -> real order placed
    r5a = _send_turn(base, t4, "the first")
    _print_turn("5a. Pick first option (expect 0 LLM calls + preview)", "the first", r5a)
    r5b = _send_turn(base, t4, "yes")
    _print_turn("5b. Confirm with 'yes' (expect 0 LLM calls + order placed)", "yes", r5b)

    print("\n--- Smoke test complete ---")
    if not r5b["reply"].lower().startswith("order placed"):
        sys.exit(1)


if __name__ == "__main__":
    main()
