"""HTTP MCP client used by the Genie agent to call /mcp/ strictly over HTTP.

Security invariant: get_safe_tools_for_llm() NEVER includes `place_order`.
"""

import json
from typing import Any

import httpx

FORBIDDEN_LLM_TOOLS: frozenset[str] = frozenset({"place_order"})

# Shortened tool descriptions sent to LLMs to cut prompt tokens per call.
_COMPACT_DESCRIPTIONS: dict[str, str] = {
    "search_restaurants": (
        "Search safe restaurants in user's city (max 3 dishes each). Diet & allergens come "
        "from profile. Unknown cuisines return empty list + notes listing valid cuisines: "
        "Biryani, Chinese, Desserts, Healthy, North Indian, Seafood, South Indian, Street Food."
    ),
    "get_menu": "Get safe menu for restaurant_id.",
    "add_to_cart": "Add/set/remove dish in cart (exact dish_id only; set 0 removes).",
    "view_cart": "View current cart, total, ETA.",
    "preview_order": "Validate cart and get 5-min confirmation preview.",
    "track_order": "Track order status and ETA.",
    "cancel_order": "Cancel order in PLACED or ACCEPTED status.",
}


def _parse_mcp_response(resp: httpx.Response) -> dict[str, Any]:
    ct = resp.headers.get("content-type", "")
    if "text/event-stream" in ct:
        for line in resp.text.splitlines():
            if line.startswith("data: "):
                return json.loads(line[6:])
        raise RuntimeError("No SSE data line in MCP response")
    return resp.json()


class MCPHttpClient:
    """Stateless Streamable HTTP client targeting the local or deployed /mcp/ endpoint."""

    def __init__(self, base_url: str, bearer_token: str, timeout: float = 15.0) -> None:
        self.mcp_url = base_url.rstrip("/") + "/mcp/"
        self.bearer_token = bearer_token
        self.timeout = timeout
        self._req_id = 0

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    async def _post(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": method,
            "params": params,
        }
        headers = {
            "Authorization": f"Bearer {self.bearer_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(self.mcp_url, json=payload, headers=headers)
            resp.raise_for_status()
            body = _parse_mcp_response(resp)
            if "error" in body:
                raise RuntimeError(f"MCP RPC error: {body['error']}")
            return body.get("result", {})

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self._post("tools/list", {})
        return list(res.get("tools", []))

    async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
        """Convert MCP tools to OpenAI tool definitions, explicitly EXCLUDING place_order."""
        tools = await self.list_tools()
        openai_tools: list[dict[str, Any]] = []
        for t in tools:
            name = t["name"]
            if name in FORBIDDEN_LLM_TOOLS:
                continue
            openai_tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": _COMPACT_DESCRIPTIONS.get(
                            name, t.get("description", "")[:120]
                        ),
                        "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
                    },
                }
            )
        return openai_tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        """Call an MCP tool over HTTP. Returns (is_error, parsed_json_payload)."""
        res = await self._post("tools/call", {"name": name, "arguments": arguments})
        is_error = bool(res.get("isError", False))
        content = res.get("content", [])
        if content and content[0].get("type") == "text":
            text = content[0].get("text", "{}")
            try:
                return is_error, json.loads(text)
            except json.JSONDecodeError:
                return is_error, {"raw": text}
        return is_error, {}
