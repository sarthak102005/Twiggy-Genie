"""Verify suggestion-chip search filters return >= 3 dishes in all 6 cities (veg & nonveg).

Usage:
    python tools/chip_check.py --base-url https://twiggy-genie-dij7.onrender.com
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

CITIES: tuple[str, ...] = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")
DIETS: tuple[str, ...] = ("veg", "nonveg")

CHIPS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("spicy<=400", {"min_spice": 3, "max_price": 400, "limit": 10}),
    ("mild<=250", {"max_spice": 1, "max_price": 250, "limit": 10}),
    ("any<=200", {"max_price": 200, "limit": 10}),
    ("any<=300", {"max_price": 300, "limit": 10}),
    ("any<=500", {"max_price": 500, "limit": 10}),
)


async def _get_token(base_url: str, *, diet: str, city: str) -> str:
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.post(
            f"{base_url}/api/eval/token",
            json={"diet": diet, "allergens": [], "city": city, "budget": 2000},
        )
        r.raise_for_status()
        return str(r.json()["token"])


def _count_dishes(result: Any) -> int:
    payload: dict[str, Any] = {}
    if getattr(result, "structured_content", None) and isinstance(result.structured_content, dict):
        payload = result.structured_content
    elif getattr(result, "content", None):
        txt = getattr(result.content[0], "text", "{}")
        try:
            payload = json.loads(txt)
        except json.JSONDecodeError:
            payload = {}
    total = 0
    for rest in payload.get("restaurants") or []:
        total += len(rest.get("matching_dishes") or [])
    return total


async def _check_city_diet(base_url: str, *, city: str, diet: str) -> dict[str, int]:
    token = await _get_token(base_url, diet=diet, city=city)
    mcp_url = f"{base_url}/mcp"
    headers = {"Authorization": f"Bearer {token}"}
    counts: dict[str, int] = {}
    async with httpx.AsyncClient(headers=headers, timeout=30.0) as http_client:
        async with streamable_http_client(mcp_url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for label, args in CHIPS:
                    res = await session.call_tool("search_restaurants", args)
                    counts[label] = _count_dishes(res)
    return counts


async def run(base_url: str) -> int:
    base_url = base_url.rstrip("/")
    thin: list[str] = []

    for diet in DIETS:
        print(f"\n=== Profile: {diet} (no allergens) ===")
        header = f"{'City':<12}" + "".join(f"{label:>12}" for label, _ in CHIPS)
        print(header)
        print("-" * len(header))
        for city in CITIES:
            counts = await _check_city_diet(base_url, city=city, diet=diet)
            row = f"{city:<12}"
            for label, _ in CHIPS:
                n = counts[label]
                flag = "!" if n < 3 else " "
                if n < 3:
                    thin.append(f"{diet} / {city} / {label}: {n}")
                row += f"{n:>11}{flag}"
            print(row)

    print()
    if thin:
        print("THIN (<3 dishes):")
        for t in thin:
            print(f"  - {t}")
        return 1
    print("ALL cells returned >= 3 dishes.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--base-url",
        default="https://twiggy-genie-dij7.onrender.com",
        help="Base URL of the Twiggy Genie server",
    )
    args = parser.parse_args()
    return asyncio.run(run(args.base_url))


if __name__ == "__main__":
    sys.exit(main())
