"""Tests for deterministic cart-item swap/modify handler and truthful limit-hit replies."""

from __future__ import annotations

import asyncio
from typing import Any

from app.agent.graph import MAX_MODEL_CALLS, build_genie_graph
from app.llm.router import LLMResponse


class _TadkaMcp:
    """In-memory MCP serving Tadka Cafe 73 (R073) paneer & rice dishes."""

    def __init__(
        self,
        *,
        initial_cart: dict[str, Any],
        extra_dishes: list[dict[str, Any]] | None = None,
        exclude_allergens: list[str] | None = None,
    ) -> None:
        self.cart = dict(initial_cart)
        self.cart["items"] = [dict(it) for it in initial_cart.get("items") or []]
        self.preview_version: int | None = None
        self.preview_cid: str | None = None
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.profile_allergens = set(exclude_allergens or [])
        self.dishes = extra_dishes if extra_dishes is not None else [
            {
                "id": "D1815",
                "name": "Kadai Paneer (Regular)",
                "price": 272,
                "spice_level": 4,
                "rating": 4.5,
                "eta_minutes": 26,
                "allergens": ["dairy"],
            },
            {
                "id": "D1819",
                "name": "Paneer Butter Masala (Large)",
                "price": 272,
                "spice_level": 1,
                "rating": 4.2,
                "eta_minutes": 26,
                "allergens": ["dairy"],
            },
            {
                "id": "D1817",
                "name": "Paneer Butter Masala (Special)",
                "price": 409,
                "spice_level": 1,
                "rating": 4.7,
                "eta_minutes": 26,
                "allergens": ["dairy"],
            },
            {
                "id": "D1810",
                "name": "Jeera Rice (Large)",
                "price": 341,
                "spice_level": 0,
                "rating": 4.6,
                "eta_minutes": 24,
                "allergens": [],
            },
        ]

    async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
        return []

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        self.calls.append((name, dict(arguments)))
        if name == "get_menu":
            blocked = self.profile_allergens | set(arguments.get("exclude_allergens") or [])
            safe = [d for d in self.dishes if not (set(d.get("allergens") or []) & blocked)]
            return False, {
                "restaurant": {
                    "id": self.cart.get("restaurant_id") or "R073",
                    "name": self.cart.get("restaurant_name") or "Tadka Cafe 73",
                    "cuisine": "North Indian",
                    "is_open": True,
                    "eta_minutes": 26,
                },
                "dishes": safe,
                "hidden_count": len(self.dishes) - len(safe),
            }
        if name == "add_to_cart":
            did = str(arguments["dish_id"])
            qty = int(arguments.get("quantity", 1))
            mode = str(arguments.get("mode", "add"))
            self.cart["version"] = int(self.cart.get("version", 1)) + 1
            if mode == "set" and qty == 0:
                self.cart["items"] = [it for it in self.cart["items"] if it["dish_id"] != did]
            else:
                dish = next(d for d in self.dishes if d["id"] == did)
                self.cart["items"].append(
                    {
                        "dish_id": did,
                        "name": dish["name"],
                        "unit_price": dish["price"],
                        "quantity": qty,
                        "line_total": dish["price"] * qty,
                    }
                )
            self.cart["total"] = sum(int(it["line_total"]) for it in self.cart["items"])
            return False, {**self.cart, "items": [dict(it) for it in self.cart["items"]]}
        if name == "preview_order":
            self.preview_version = int(self.cart["version"])
            self.preview_cid = f"cid-v{self.preview_version}"
            return False, {
                "confirmation_id": self.preview_cid,
                "cart_version": self.preview_version,
                "total": self.cart["total"],
                "eta_minutes": 26,
                "snapshot": {
                    "restaurant_id": self.cart["restaurant_id"],
                    "restaurant_name": self.cart["restaurant_name"],
                    "items": [dict(it) for it in self.cart["items"]],
                    "total": self.cart["total"],
                    "eta_minutes": 26,
                },
            }
        if name == "place_order":
            if arguments.get("confirmation_id") != self.preview_cid:
                return True, {"code": "CONFIRMATION_INVALID", "message": "Invalid confirmation id."}
            return False, {
                "order_id": "ord-1",
                "status": "PLACED",
                "total": self.cart["total"],
                "eta_minutes": 26,
            }
        return False, {}


class _NeverLLM:
    async def complete(self, **kwargs: Any) -> LLMResponse:
        raise AssertionError("Deterministic swap must use 0 LLM calls")


def _base_cart() -> dict[str, Any]:
    return {
        "version": 1,
        "restaurant_id": "R073",
        "restaurant_name": "Tadka Cafe 73",
        "items": [
            {
                "dish_id": "D1815",
                "name": "Kadai Paneer (Regular)",
                "unit_price": 272,
                "quantity": 1,
                "line_total": 272,
            }
        ],
        "total": 272,
    }


def test_swap_paneer_less_spicy_picks_milder_paneer_not_rice() -> None:
    mcp = _TadkaMcp(initial_cart=_base_cart())
    graph = build_genie_graph(mcp_client=mcp, llm_router=_NeverLLM())  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "Swap the paneer for something less spicy",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": _base_cart(),
                "pending_preview": {"confirmation_id": "cid-v1", "cart_version": 1},
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert out["cart"]["items"][0]["dish_id"] == "D1819"
    assert "Paneer Butter Masala (Large)" in out["final_reply"]
    assert "Jeera Rice" not in out["final_reply"]
    assert "spice 4" in out["final_reply"]
    assert "spice 1" in out["final_reply"]
    assert "₹272" in out["final_reply"]
    # Old confirmation id is invalidated after the swap bumps cart.version
    assert out["cart"]["version"] == 3
    err, res = asyncio.run(mcp.call_tool("place_order", {"confirmation_id": "cid-v1"}))
    assert err and res["code"] == "CONFIRMATION_INVALID"


def test_make_it_less_spicy_no_term_and_swap_biryani_cheaper() -> None:
    mcp = _TadkaMcp(initial_cart=_base_cart())
    graph = build_genie_graph(mcp_client=mcp, llm_router=_NeverLLM())  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "make it less spicy",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": _base_cart(),
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert out["cart"]["items"][0]["dish_id"] == "D1819"

    # Swap biryani for something cheaper
    b_cart = {
        "version": 1,
        "restaurant_id": "R020",
        "restaurant_name": "Biryani House 20",
        "items": [
            {
                "dish_id": "B01",
                "name": "Royal Veg Biryani",
                "unit_price": 380,
                "quantity": 1,
                "line_total": 380,
            }
        ],
        "total": 380,
    }
    b_mcp = _TadkaMcp(
        initial_cart=b_cart,
        extra_dishes=[
            {
                "id": "B01",
                "name": "Royal Veg Biryani",
                "price": 380,
                "spice_level": 3,
                "rating": 4.6,
                "allergens": [],
            },
            {
                "id": "B02",
                "name": "Veg Dum Biryani",
                "price": 260,
                "spice_level": 2,
                "rating": 4.5,
                "allergens": [],
            },
        ],
    )
    b_graph = build_genie_graph(mcp_client=b_mcp, llm_router=_NeverLLM())  # type: ignore[arg-type]
    b_out = asyncio.run(
        b_graph.ainvoke(
            {
                "user_text": "swap the biryani for something cheaper",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Hyderabad",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": b_cart,
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert b_out["cart"]["items"][0]["dish_id"] == "B02"
    assert "₹260" in b_out["final_reply"]


def test_two_paneer_lines_asks_which_one() -> None:
    two_cart = {
        "version": 1,
        "restaurant_id": "R073",
        "restaurant_name": "Tadka Cafe 73",
        "items": [
            {
                "dish_id": "D1815",
                "name": "Kadai Paneer (Regular)",
                "unit_price": 272,
                "quantity": 1,
                "line_total": 272,
            },
            {
                "dish_id": "D1804",
                "name": "Paneer Butter Masala",
                "unit_price": 409,
                "quantity": 1,
                "line_total": 409,
            },
        ],
        "total": 681,
    }
    mcp = _TadkaMcp(initial_cart=two_cart)
    graph = build_genie_graph(mcp_client=mcp, llm_router=_NeverLLM())  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "swap the paneer for something less spicy",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": two_cart,
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "which one" in out["final_reply"].lower()
    assert "Kadai Paneer" in out["final_reply"]
    assert "Paneer Butter Masala" in out["final_reply"]


def test_no_valid_alternative_and_allergen_excludes_best_match() -> None:
    # Allergen (dairy) excludes all milder paneer dishes -> falls back to Jeera Rice (no dairy)
    mcp_alg = _TadkaMcp(initial_cart=_base_cart(), exclude_allergens=["dairy"])
    graph_alg = build_genie_graph(mcp_client=mcp_alg, llm_router=_NeverLLM())  # type: ignore[arg-type]
    out_alg = asyncio.run(
        graph_alg.ainvoke(
            {
                "user_text": "make it less spicy",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": ["dairy"],
                "session_allergens": [],
                "cart": _base_cart(),
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert out_alg["cart"]["items"][0]["dish_id"] == "D1810"  # safe Jeera Rice

    # No valid strictly milder alternative at all
    single_dish_mcp = _TadkaMcp(
        initial_cart=_base_cart(),
        extra_dishes=[
            {
                "id": "D1815",
                "name": "Kadai Paneer (Regular)",
                "price": 272,
                "spice_level": 4,
                "rating": 4.5,
                "allergens": ["dairy"],
            },
            {
                "id": "D1899",
                "name": "Chilli Paneer (Extra)",
                "price": 290,
                "spice_level": 5,
                "rating": 4.3,
                "allergens": ["dairy"],
            },
        ],
    )
    graph_none = build_genie_graph(mcp_client=single_dish_mcp, llm_router=_NeverLLM())  # type: ignore[arg-type]
    out_none = asyncio.run(
        graph_none.ainvoke(
            {
                "user_text": "make it less spicy",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Bengaluru",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": _base_cart(),
                "pending_preview": None,
                "history": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert "no safe less spicy alternative" in out_none["final_reply"].lower()
    assert "Chilli Paneer (Extra)" in out_none["final_reply"]


def test_limit_hit_reply_reflects_changed_cart_and_emits_events() -> None:
    emitted: list[str] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        emitted.append(ev)

    changed_cart = {
        "version": 3,
        "restaurant_id": "R073",
        "restaurant_name": "Tadka Cafe 73",
        "items": [
            {
                "dish_id": "D1810",
                "name": "Jeera Rice (Large)",
                "unit_price": 341,
                "quantity": 1,
                "line_total": 341,
            }
        ],
        "total": 341,
    }
    graph = build_genie_graph(
        mcp_client=_TadkaMcp(initial_cart=changed_cart),  # type: ignore[arg-type]
        llm_router=_NeverLLM(),  # type: ignore[arg-type]
        emit=emit,
    )
    # Invoke directly into agent_llm via a dummy state with model_calls already at MAX_MODEL_CALLS
    # by testing the exact helper path through a non-matching prompt that hits agent_llm
    node_fn = graph.nodes["agent_llm"].bound
    out = asyncio.run(
        node_fn.ainvoke(
            {
                "model_calls": MAX_MODEL_CALLS,
                "initial_cart_version": 1,
                "cart": changed_cart,
                "pending_preview": {"confirmation_id": "cid-new", "total": 341},
            }
        )
    )
    reply = str(out["final_reply"])
    assert "Jeera Rice (Large)" in reply
    assert "₹341" in reply
    assert "hit the per-turn limit" not in reply.lower()
    assert "cart" in emitted
    assert "preview" in emitted
