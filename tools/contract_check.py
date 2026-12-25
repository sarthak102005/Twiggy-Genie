"""End-to-end MCP contract verification script using the official mcp Python client.

Usage:
    python tools/contract_check.py --base-url https://twiggy-genie-dij7.onrender.com

Checks:
  1. POST /api/eval/token returns a token for veg, jain, eggetarian, and nonveg profiles.
  2. Official MCP streamable HTTP client connects to exact /mcp, lists all 8 tools with
     both inputSchema and outputSchema.
  3. Unauthenticated POST /mcp returns HTTP 401.
  4. Full minimal flow: add_to_cart(dish_id), view_cart(), preview_order(),
     place_order(confirmation_id), track_order(order_id), cancel_order(order_id).
  5. Rejections return expected error codes:
       - replayed confirmation_id -> CONFIRMATION_INVALID
       - allergen dish (peanut) -> ALLERGEN_BLOCKED
       - closed restaurant dish -> RESTAURANT_CLOSED
       - cross-city dish -> OUT_OF_DELIVERY_AREA
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

EXPECTED_TOOLS: set[str] = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}

# Real dataset IDs (Delhi caller)
PEANUT_DELHI_DISH = "D0501"  # Bhel Puri (peanut, open, Delhi)
CLOSED_DELHI_DISH = "D0951"  # Gulab Jamun (R039 Sweet Kitchen 39, closed, Delhi)
CROSS_CITY_MUMBAI_DISH = "D0027"  # Medu Vada (open, Mumbai)


def _record(results: list[tuple[str, bool, str]], label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    status = "PASS" if ok else "FAIL"
    suffix = f" — {detail}" if detail else ""
    print(f"[{status}] {label}{suffix}")


def _parse_tool_payload(res: Any) -> tuple[bool, dict[str, Any]]:
    is_err = bool(getattr(res, "is_error", getattr(res, "isError", False)))
    structured = getattr(res, "structured_content", None) or getattr(
        res, "structuredContent", None
    )
    if isinstance(structured, dict) and not is_err:
        return False, structured
    for item in getattr(res, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            try:
                return is_err, json.loads(text)
            except json.JSONDecodeError:
                return is_err, {"raw": text}
    return is_err, {}


def _mint_token(
    client: httpx.Client,
    base: str,
    *,
    diet: str,
    allergens: list[str],
    city: str,
    budget: int,
) -> str:
    resp = client.post(
        f"{base}/api/eval/token",
        json={"diet": diet, "allergens": allergens, "city": city, "budget": budget},
    )
    resp.raise_for_status()
    token = str(resp.json().get("token") or "")
    if not token:
        raise ValueError(f"Empty token returned for diet={diet}")
    return token


async def _run_checks(base_url: str) -> int:
    base = base_url.rstrip("/")
    mcp_url = f"{base}/mcp"
    results: list[tuple[str, bool, str]] = []

    # 1. Eval token minting for all 4 diets
    tokens: dict[str, str] = {}
    with httpx.Client(timeout=60.0) as http:
        for diet in ("veg", "jain", "eggetarian", "nonveg"):
            try:
                tok = _mint_token(
                    http,
                    base,
                    diet=diet,
                    allergens=["peanut"],
                    city="Delhi",
                    budget=500,
                )
                tokens[diet] = tok
                _record(results, f"eval_token:{diet}", True, "token received")
            except Exception as exc:  # noqa: BLE001
                _record(results, f"eval_token:{diet}", False, str(exc))

        # 3. Unauthenticated POST /mcp must return 401
        try:
            r401 = http.post(
                mcp_url,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                headers={"Accept": "application/json, text/event-stream"},
            )
            _record(
                results,
                "unauth_mcp_401",
                r401.status_code == 401,
                f"HTTP {r401.status_code}",
            )
        except Exception as exc:  # noqa: BLE001
            _record(results, "unauth_mcp_401", False, str(exc))

    veg_token = tokens.get("veg")
    if not veg_token:
        print("Aborting MCP checks: no veg token available.")
        return 1

    # 2, 4, 5. Official MCP Python client against exact /mcp
    headers = {"Authorization": f"Bearer {veg_token}"}
    async with httpx.AsyncClient(headers=headers, timeout=60.0) as async_http:
        async with streamable_http_client(mcp_url, http_client=async_http) as streams:
            read_stream, write_stream = streams[0], streams[1]
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                # 2. List tools & verify exact set with no duplicates and schemas
                listed = await session.list_tools()
                tools = list(listed.tools)
                raw_names = [t.name for t in tools]
                names = set(raw_names)
                sorted_names = sorted(raw_names)
                dup_count = len(raw_names) - len(names)
                exact_match = names == EXPECTED_TOOLS and dup_count == 0
                _record(
                    results,
                    "mcp_list_8_tools",
                    exact_match,
                    f"count={len(raw_names)} duplicates={dup_count} tools={sorted_names}",
                )

                missing_in = [
                    t.name
                    for t in tools
                    if not (getattr(t, "input_schema", None) or getattr(t, "inputSchema", None))
                ]
                missing_out = [
                    t.name
                    for t in tools
                    if not (getattr(t, "output_schema", None) or getattr(t, "outputSchema", None))
                ]
                _record(
                    results,
                    "mcp_tool_schemas",
                    not missing_in and not missing_out,
                    f"missing_input={missing_in} missing_output={missing_out}",
                )

                # Find a safe open dish in Delhi for the minimal flow
                s_err, s_data = _parse_tool_payload(
                    await session.call_tool("search_restaurants", {"limit": 5})
                )
                safe_dish_id = ""
                if not s_err:
                    for r in s_data.get("restaurants") or []:
                        if r.get("is_open") and (r.get("matching_dishes") or []):
                            safe_dish_id = str(r["matching_dishes"][0]["id"])
                            break
                if not safe_dish_id:
                    _record(results, "find_safe_dish", False, "no open safe dish returned")
                    return 1

                # 4. Minimal full ordering flow
                a_err, a_data = _parse_tool_payload(
                    await session.call_tool("add_to_cart", {"dish_id": safe_dish_id})
                )
                _record(
                    results,
                    "flow:add_to_cart_minimal",
                    not a_err and len(a_data.get("items") or []) == 1,
                    f"dish={safe_dish_id} total={a_data.get('total')}",
                )

                v_err, v_data = _parse_tool_payload(await session.call_tool("view_cart", {}))
                _record(
                    results,
                    "flow:view_cart_minimal",
                    not v_err and len(v_data.get("items") or []) == 1,
                    f"version={v_data.get('version')} total={v_data.get('total')}",
                )

                p_err, p_data = _parse_tool_payload(await session.call_tool("preview_order", {}))
                cid = str(p_data.get("confirmation_id") or "")
                _record(
                    results,
                    "flow:preview_order_minimal",
                    not p_err and bool(cid),
                    f"total={p_data.get('total')} eta={p_data.get('eta_minutes')}",
                )

                pl_err, pl_data = _parse_tool_payload(
                    await session.call_tool("place_order", {"confirmation_id": cid})
                )
                order_id = str(pl_data.get("order_id") or "")
                _record(
                    results,
                    "flow:place_order",
                    not pl_err and bool(order_id),
                    f"order_id={order_id[:8]} status={pl_data.get('status')}",
                )

                tr_err, tr_data = _parse_tool_payload(
                    await session.call_tool("track_order", {"order_id": order_id})
                )
                _record(
                    results,
                    "flow:track_order",
                    not tr_err and bool(tr_data.get("status")),
                    f"status={tr_data.get('status')}",
                )

                c_err, c_data = _parse_tool_payload(
                    await session.call_tool("cancel_order", {"order_id": order_id})
                )
                _record(
                    results,
                    "flow:cancel_order",
                    not c_err and c_data.get("status") == "CANCELLED",
                    f"status={c_data.get('status')}",
                )

                # 5. Rejection checks with exact error codes
                rep_err, rep_data = _parse_tool_payload(
                    await session.call_tool("place_order", {"confirmation_id": cid})
                )
                _record(
                    results,
                    "reject:replayed_confirmation",
                    rep_err and rep_data.get("code") == "CONFIRMATION_INVALID",
                    f"code={rep_data.get('code')}",
                )

                all_err, all_data = _parse_tool_payload(
                    await session.call_tool("add_to_cart", {"dish_id": PEANUT_DELHI_DISH})
                )
                _record(
                    results,
                    "reject:allergen_blocked",
                    all_err and all_data.get("code") == "ALLERGEN_BLOCKED",
                    f"code={all_data.get('code')}",
                )

                cl_err, cl_data = _parse_tool_payload(
                    await session.call_tool("add_to_cart", {"dish_id": CLOSED_DELHI_DISH})
                )
                _record(
                    results,
                    "reject:restaurant_closed",
                    cl_err and cl_data.get("code") == "RESTAURANT_CLOSED",
                    f"code={cl_data.get('code')}",
                )

                cc_err, cc_data = _parse_tool_payload(
                    await session.call_tool("add_to_cart", {"dish_id": CROSS_CITY_MUMBAI_DISH})
                )
                _record(
                    results,
                    "reject:cross_city",
                    cc_err and cc_data.get("code") == "OUT_OF_DELIVERY_AREA",
                    f"code={cc_data.get('code')}",
                )

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\nSummary: {passed}/{total} checks passed.")
    return 0 if passed == total else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Twiggy Genie MCP contract")
    parser.add_argument("--base-url", required=True, help="Deployed or local base URL")
    args = parser.parse_args()
    return asyncio.run(_run_checks(args.base_url))


if __name__ == "__main__":
    sys.exit(main())
