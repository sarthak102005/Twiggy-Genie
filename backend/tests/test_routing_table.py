"""Routing table regression tests ensuring browse/search phrases never trigger quantity_edit."""

from __future__ import annotations

import pytest

from app.agent.constraints import is_browse_only_intent, needs_clarification
from app.agent.entity_resolver import extract_hard_terms, find_missing_hard_terms
from app.agent.options import resolve_option_pick
from app.agent.quantity_edit import extract_quantity_edit
from app.agent.restaurant_menu import extract_restaurant_browse

_OPTS = [
    {
        "dish_id": "D0001",
        "name": "Mysore Masala Dosa",
        "restaurant_id": "R001",
        "restaurant_name": "Dosa Hub 1",
        "price": 150,
    },
    {
        "dish_id": "D1801",
        "name": "Paneer Butter Masala",
        "restaurant_id": "R073",
        "restaurant_name": "Tadka Cafe 73",
        "price": 260,
    },
]
_CART_1 = {
    "version": 1,
    "restaurant_id": "R073",
    "restaurant_name": "Tadka Cafe 73",
    "items": [{"dish_id": "D1801", "name": "Paneer Butter Masala", "quantity": 1}],
}
_CART_0: dict[str, object] = {"version": 0, "items": []}


def _classify_route(cart: dict[str, object], msg: str) -> str:
    has_cart = bool(cart.get("items"))
    qe = extract_quantity_edit(msg, has_cart=has_cart)
    if qe is not None:
        return f"quantity_edit({qe.op},{qe.value})"
    rb = extract_restaurant_browse(msg)
    if rb is not None:
        return f"restaurant_menu({rb['id']})"
    if resolve_option_pick(msg, _OPTS) is not None:
        return "pick_option"
    if needs_clarification(msg, cart_is_empty=not has_cart) is not None:
        return "clarify"
    if find_missing_hard_terms(msg, city="Bengaluru", diet="veg", allergens=[]):
        return "not_found"
    ht = extract_hard_terms(msg)
    if any(t.kind in {"dish", "cuisine"} for t in ht):
        return f"prefetch_options(browse={is_browse_only_intent(msg)})"
    return f"agent_llm(browse={is_browse_only_intent(msg)})"


_ROUTING_TABLE: list[tuple[bool, str, str]] = [
    (True, "2", "pick_option"),
    (True, "2 please", "quantity_edit(set,2)"),
    (True, "make it 2", "quantity_edit(set,2)"),
    (True, "another", "quantity_edit(add,1)"),
    (True, "one more", "quantity_edit(add,1)"),
    # Crucial: must NOT hijack browse/search into quantity_edit!
    (True, "show me another option", "agent_llm(browse=True)"),
    (True, "another dessert", "prefetch_options(browse=True)"),
    (True, "the first", "pick_option"),
    (False, "make it 2", "clarify"),
    (False, "2 please", "agent_llm(browse=False)"),
    (False, "egg fried rice please", "not_found"),
    (False, "paneer chahiye", "prefetch_options(browse=False)"),
    (False, "Tadka Cafe 73", "restaurant_menu(R073)"),
    (False, "tadka cafe", "agent_llm(browse=True)"),
    (False, "show me tadka", "agent_llm(browse=True)"),
]


@pytest.mark.parametrize("has_cart,msg,expected", _ROUTING_TABLE)
def test_routing_table(has_cart: bool, msg: str, expected: str) -> None:
    cart = _CART_1 if has_cart else _CART_0
    assert _classify_route(cart, msg) == expected
