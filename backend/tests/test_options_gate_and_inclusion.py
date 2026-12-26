"""Tests for single emit_options choke point, include_allergens, spice module, and cart cards."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app.agent.constraints import extract_included_allergens
from app.agent.graph import build_genie_graph
from app.agent.grounding import AllowedFacts, validate_reply_grounding
from app.agent.options_gate import (
    OptionsContext,
    card_passes_filters,
    emit_options,
    load_catalog_index,
    normalize_dish_name,
)
from app.agent.spice import (
    SPICE_MAX_MILD,
    SPICE_MEDIUM_RANGE,
    SPICE_MIN_SPICY,
    SPICE_MIN_VERY_SPICY,
    clamp_spice,
    extract_relative_spice,
    extract_spice_constraints,
    format_spice_label,
    is_spiciest_request,
    is_sweet_request,
)
from app.core.constants import Allergen
from app.llm.router import LLMResponse, ToolCallSpec
from app.mcp.schemas import CartItemOut, CartOutput
from app.mcp.server import mcp_server

REQUIRED_CARD_FIELDS = ("name", "restaurant_name", "price", "spice_level", "eta_minutes", "rating")


def _sample_catalog_cards(limit: int = 80) -> list[dict[str, Any]]:
    idx = load_catalog_index()
    out: list[dict[str, Any]] = []
    for did, meta in list(idx.items())[:limit]:
        out.append({"dish_id": did, "eta_minutes": max(15, int(meta.get("prep_minutes") or 15))})
    return out


# ---------------------------------------------------------------------------
# 1. Table-driven 40-case matrix across messages x profiles
# ---------------------------------------------------------------------------

_MATRIX_CASES: list[tuple[str, str, list[str], dict[str, Any]]] = [
    (
        "mildly spicy options with soy under 500",
        "veg",
        [],
        {"max_price": 500, "min_spice": 2, "max_spice": 3},
    ),
    ("options that contain gluten and dairy", "veg", [], {}),
    ("options that contain gluten or dairy", "veg", [], {}),
    ("options with dairy", "veg", [], {"max_price": 400}),
    ("options with peanut", "nonveg", [], {}),
    ("options with tree nut", "veg", [], {}),
    ("options with egg", "eggetarian", [], {}),
    ("options with shellfish", "nonveg", [], {}),
    ("dishes containing soy and gluten", "veg", [], {}),
    ("dishes containing dairy or egg", "eggetarian", [], {}),
    ("jisme soy ho", "veg", [], {"max_price": 500}),
    ("has gluten and dairy", "jain", [], {}),
    ("less spicy but soy remains", "veg", [], {"max_spice": 2}),
    ("spicy veg under 300", "veg", [], {"max_price": 300}),
    ("very spicy dish under 500", "nonveg", ["peanut"], {"max_price": 500}),
    ("mild dish under 250", "veg", ["shellfish"], {"max_price": 250}),
    ("medium spicy under 350", "veg", [], {"max_price": 350}),
    ("spicy vegan no dairy", "veg", ["dairy"], {}),
    ("no peanuts under 400", "veg", ["peanut"], {"max_price": 400}),
    ("no gluten", "veg", ["gluten"], {}),
    ("no soy", "veg", ["soy"], {}),
    ("no dairy and no egg", "veg", ["dairy", "egg"], {}),
    ("apart from dosa", "veg", [], {"excluded_terms": ("dosa",)}),
    ("other than paneer", "veg", [], {"excluded_terms": ("paneer",)}),
    ("except biryani", "nonveg", [], {"excluded_terms": ("biryani",)}),
    ("dosa ke alawa kuch", "veg", [], {"excluded_terms": ("dosa",)}),
    ("something sweet", "veg", [], {"sweet_only": True}),
    ("mithai under 300", "veg", [], {"sweet_only": True, "max_price": 300}),
    ("dessert with dairy", "veg", [], {"sweet_only": True}),
    ("spicy savoury dish", "veg", [], {"exclude_sweets": True, "min_spice": 3}),
    ("veg dish between 200 and 400", "veg", [], {"min_price": 200, "max_price": 400}),
    ("dish above 300", "nonveg", [], {"min_price": 300}),
    ("dish under 180", "veg", [], {"max_price": 180}),
    ("jain dish under 350", "jain", [], {"max_price": 350}),
    ("eggetarian dish with egg", "eggetarian", [], {}),
    ("nonveg dish no shellfish", "nonveg", ["shellfish"], {}),
    ("veg dish in 25 minutes", "veg", [], {"max_eta_min": 25}),
    (
        "spicy dish in 30 minutes no peanut",
        "nonveg",
        ["peanut"],
        {"max_eta_min": 30, "min_spice": 3},
    ),
    ("with soy when profile excludes soy", "veg", ["soy"], {}),
    ("mild dish with dairy under 450", "veg", ["peanut"], {"max_price": 450, "max_spice": 1}),
]


@pytest.mark.parametrize("message,diet,prof_allergens,extra", _MATRIX_CASES)
def test_emit_options_matrix_40_cases(
    message: str,
    diet: str,
    prof_allergens: list[str],
    extra: dict[str, Any],
) -> None:
    emitted: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    req_algs, req_mode = extract_included_allergens(message)
    min_sp, max_sp = extract_spice_constraints(message)
    if "min_spice" in extra:
        min_sp = extra["min_spice"]
    if "max_spice" in extra:
        max_sp = extra["max_spice"]

    pool = _sample_catalog_cards(120)
    # Pick one matching dish name (if any) to verify reply-named dish inclusion.
    idx = load_catalog_index()
    ctx = OptionsContext(
        emit=emit,
        diet=diet,
        excluded_allergens=tuple(prof_allergens),
        required_allergens=tuple(req_algs),
        required_allergens_mode=req_mode,
        min_price=extra.get("min_price"),
        max_price=extra.get("max_price"),
        max_eta_min=extra.get("max_eta_min"),
        min_spice=min_sp,
        max_spice=max_sp,
        excluded_terms=tuple(extra.get("excluded_terms") or ()),
        sweet_only=bool(extra.get("sweet_only", False)),
        exclude_sweets=bool(extra.get("exclude_sweets", False)),
        candidate_pool=pool,
        max_options=5,
        catalog_by_id=idx,
    )

    # First pass to pick a valid reply dish name (when one exists).
    probe: list[str] = []
    for raw in pool:
        dmeta = idx[raw["dish_id"]]
        cand_card = {
            **dmeta,
            "eta_minutes": raw["eta_minutes"],
            "_cuisine": dmeta.get("cuisine", ""),
            "_veg_type": dmeta.get("veg_type", ""),
            "_jain_friendly": dmeta.get("jain_friendly", False),
        }
        if card_passes_filters(cand_card, ctx):
            probe.append(dmeta["name"])
            break

    reply_text = f"Try {normalize_dish_name(probe[0]).title()}!" if probe else ""
    ctx.reply_text = reply_text

    final = asyncio.run(emit_options(ctx, pool))
    assert len(emitted) == 1
    assert emitted[0] == final

    # (i) Every emitted card satisfies every active filter.
    for card in final:
        dmeta = idx[card["dish_id"]]
        check_card = {
            **card,
            "_cuisine": dmeta.get("cuisine", ""),
            "_veg_type": dmeta.get("veg_type", ""),
            "_jain_friendly": dmeta.get("jain_friendly", False),
        }
        assert card_passes_filters(check_card, ctx), f"{message}: card violated filter: {card}"
        # (ii) Every emitted card has all six required fields (plus allergens).
        for fld in REQUIRED_CARD_FIELDS:
            assert fld in card and card[fld] is not None, f"{message}: missing {fld} in {card}"
        assert "allergens" in card

    # (iii) Every dish named in the reply is among the emitted cards.
    if probe:
        norm_emitted = {normalize_dish_name(c["name"]) for c in final}
        assert normalize_dish_name(probe[0]) in norm_emitted, f"{message}: reply dish missing"


# ---------------------------------------------------------------------------
# 2. Allergen parser & end-to-end live-bug regression tests
# ---------------------------------------------------------------------------


def test_extract_included_allergens_variants() -> None:
    assert extract_included_allergens("mildly spicy options with soy under 500") == (["soy"], "all")
    assert extract_included_allergens("options that contain gluten and dairy") == (
        ["dairy", "gluten"],
        "all",
    )
    assert extract_included_allergens("options that contain gluten or dairy") == (
        ["dairy", "gluten"],
        "any",
    )
    assert extract_included_allergens("dishes containing soy") == (["soy"], "all")
    assert extract_included_allergens("has peanut") == (["peanut"], "all")
    assert extract_included_allergens("jisme dairy ho") == (["dairy"], "all")
    assert extract_included_allergens("less spicy but soy remains") == (["soy"], "all")
    # Exclusions must never parse as inclusions.
    assert extract_included_allergens("no soy please") == ([], "all")
    assert extract_included_allergens("without dairy or gluten") == ([], "all")


def test_with_soy_profile_conflict_blocks_and_emits_empty() -> None:
    emitted: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            raise AssertionError("Should not call MCP tool on profile allergen conflict")

    class _LLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            raise AssertionError("Should not call LLM on profile allergen conflict")

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_LLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "mildly spicy options with soy under 500",
                "confirm_pressed": False,
                "diet": "veg",
                "profile_allergens": ["soy"],
                "session_allergens": [],
                "city": "Delhi",
                "last_options": [{"dish_id": "D0001", "name": "Stale Dish"}],
                "tool_trace": [],
            }
        )
    )
    assert "soy" in str(out.get("final_reply") or "").lower()
    assert "excluded" in str(out.get("final_reply") or "").lower()
    assert emitted and emitted[-1] == []


def test_contain_gluten_and_dairy_prefetches_and_drops_non_matching_cards() -> None:
    emitted: list[list[dict[str, Any]]] = []
    seen_calls: list[tuple[str, dict[str, Any]]] = []
    idx = load_catalog_index()
    both_id = next(
        did
        for did, m in idx.items()
        if m["veg_type"] == "veg" and {"gluten", "dairy"}.issubset(set(m["allergens"]))
    )
    neither_id = next(
        did
        for did, m in idx.items()
        if m["veg_type"] == "veg" and not ({"gluten", "dairy"} & set(m["allergens"]))
    )
    both_meta = idx[both_id]
    neither_meta = idx[neither_id]

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {"name": "search_restaurants", "parameters": {"type": "object"}},
                }
            ]

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            seen_calls.append((name, dict(args)))
            return False, {
                "restaurants": [
                    {
                        "id": both_meta["restaurant_id"],
                        "name": both_meta["restaurant_name"],
                        "cuisine": both_meta["cuisine"],
                        "is_open": True,
                        "eta_minutes": 25,
                        "matching_dishes": [
                            {
                                "id": both_id,
                                "name": both_meta["name"],
                                "price": both_meta["price"],
                                "spice_level": both_meta["spice_level"],
                                "rating": both_meta["rating"],
                                "eta_minutes": 25,
                                "allergens": both_meta["allergens"],
                            },
                            {
                                # Sneaky non-matching dish — emit_options MUST drop it.
                                "id": neither_id,
                                "name": neither_meta["name"],
                                "price": neither_meta["price"],
                                "spice_level": neither_meta["spice_level"],
                                "rating": neither_meta["rating"],
                                "eta_minutes": 25,
                                "allergens": neither_meta["allergens"],
                            },
                        ],
                    }
                ]
            }

    class _LLM:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            return LLMResponse(
                content=(
                    f"Try {both_meta['name']} from {both_meta['restaurant_name']} "
                    f"(₹{both_meta['price']}, spice {both_meta['spice_level']}/5)."
                ),
                tool_calls=[],
                provider="mock",
                model="mock-1",
                input_tokens=20,
                output_tokens=10,
                latency_ms=1,
            )

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_LLM(), emit=emit)  # type: ignore[arg-type]
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "options that contain gluten and dairy",
                "confirm_pressed": False,
                "diet": "veg",
                "profile_allergens": [],
                "session_allergens": [],
                "city": "Delhi",
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert seen_calls and seen_calls[0][0] == "search_restaurants"
    assert seen_calls[0][1].get("include_allergens") == ["dairy", "gluten"]
    assert seen_calls[0][1].get("include_allergens_mode") == "all"
    assert emitted
    final_cards = emitted[-1]
    assert final_cards
    for c in final_cards:
        assert {"gluten", "dairy"}.issubset(set(c["allergens"]))
        for fld in REQUIRED_CARD_FIELDS:
            assert fld in c and c[fld] is not None


def test_cart_add_cards_include_catalog_spice_and_keep_valid_alternatives() -> None:
    emitted: list[list[dict[str, Any]]] = []
    idx = load_catalog_index()
    soy_dishes = [
        (did, m)
        for did, m in idx.items()
        if m["veg_type"] == "veg" and "soy" in m["allergens"] and m["price"] <= 500
        and 2 <= m["spice_level"] <= 3
    ]
    assert len(soy_dishes) >= 2
    d1_id, d1 = soy_dishes[0]
    d2_id, d2 = soy_dishes[1]

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return [
                {
                    "type": "function",
                    "function": {"name": "search_restaurants", "parameters": {"type": "object"}},
                },
                {
                    "type": "function",
                    "function": {"name": "add_to_cart", "parameters": {"type": "object"}},
                },
            ]

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            if name == "search_restaurants":
                return False, {
                    "restaurants": [
                        {
                            "id": d1["restaurant_id"],
                            "name": d1["restaurant_name"],
                            "cuisine": d1["cuisine"],
                            "is_open": True,
                            "eta_minutes": 25,
                            "matching_dishes": [
                                {
                                    "id": d1_id,
                                    "name": d1["name"],
                                    "price": d1["price"],
                                    "spice_level": d1["spice_level"],
                                    "rating": d1["rating"],
                                    "eta_minutes": 25,
                                    "allergens": d1["allergens"],
                                },
                                {
                                    "id": d2_id,
                                    "name": d2["name"],
                                    "price": d2["price"],
                                    "spice_level": d2["spice_level"],
                                    "rating": d2["rating"],
                                    "eta_minutes": 25,
                                    "allergens": d2["allergens"],
                                },
                            ],
                        }
                    ]
                }
            if name == "add_to_cart":
                # Deliberately omit spice_level from cart item to verify catalog enrichment.
                return False, {
                    "version": 1,
                    "restaurant_id": d1["restaurant_id"],
                    "restaurant_name": d1["restaurant_name"],
                    "eta_minutes": 25,
                    "total": d1["price"],
                    "items": [
                        {
                            "dish_id": d1_id,
                            "name": d1["name"],
                            "unit_price": d1["price"],
                            "quantity": 1,
                            "line_total": d1["price"],
                            "veg_type": d1["veg_type"],
                            "allergens": d1["allergens"],
                        }
                    ],
                }
            return False, {}

    class _LLM:
        def __init__(self) -> None:
            self.step = 0

        async def complete(self, **kwargs: Any) -> LLMResponse:
            self.step += 1
            if self.step == 1:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCallSpec(id="s1", name="search_restaurants", arguments={"limit": 3})
                    ],
                    provider="mock",
                    model="mock-1",
                    input_tokens=10,
                    output_tokens=5,
                    latency_ms=1,
                )
            if self.step == 2:
                return LLMResponse(
                    content="",
                    tool_calls=[
                        ToolCallSpec(id="a1", name="add_to_cart", arguments={"dish_id": d1_id})
                    ],
                    provider="mock",
                    model="mock-1",
                    input_tokens=10,
                    output_tokens=5,
                    latency_ms=1,
                )
            return LLMResponse(
                content=(
                    f"Added {normalize_dish_name(d1['name']).title()} from "
                    f"{d1['restaurant_name']} for ₹{d1['price']} (spice {d1['spice_level']}/5)."
                ),
                tool_calls=[],
                provider="mock",
                model="mock-1",
                input_tokens=10,
                output_tokens=5,
                latency_ms=1,
            )

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_LLM(), emit=emit)  # type: ignore[arg-type]
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "mildly spicy options with soy under 500",
                "confirm_pressed": False,
                "diet": "veg",
                "profile_allergens": [],
                "session_allergens": [],
                "city": "Delhi",
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert emitted
    final = emitted[-1]
    assert final[0]["dish_id"] == d1_id
    assert final[0]["spice_level"] == d1["spice_level"]
    assert final[0]["rating"] == d1["rating"]
    # Valid alternative d2 is preserved alongside cart dish d1.
    assert any(c["dish_id"] == d2_id for c in final)
    for c in final:
        assert "soy" in c["allergens"]
        for fld in REQUIRED_CARD_FIELDS:
            assert fld in c and c[fld] is not None


# ---------------------------------------------------------------------------
# 3. Full 3,000-dish single-allergen partition sweep
# ---------------------------------------------------------------------------


def test_all_3000_dishes_include_exclude_partition_per_allergen() -> None:
    data_path = Path(__file__).resolve().parents[2] / "data" / "dishes.json"
    dishes = json.loads(data_path.read_text(encoding="utf-8"))
    assert len(dishes) == 3000

    for alg in Allergen:
        a = alg.value
        inc_ids = {d["id"] for d in dishes if a in {x.lower() for x in (d.get("allergens") or [])}}
        exc_ids = {
            d["id"] for d in dishes if a not in {x.lower() for x in (d.get("allergens") or [])}
        }
        assert inc_ids.isdisjoint(exc_ids)
        assert len(inc_ids) + len(exc_ids) == 3000
        assert len(inc_ids) > 0
        assert len(exc_ids) > 0


# ---------------------------------------------------------------------------
# 4. Unified spice module & vague spice-range grounding rewrite
# ---------------------------------------------------------------------------


def test_spice_vocabulary_single_module_and_range_rewrite() -> None:
    assert SPICE_MAX_MILD == 1
    assert SPICE_MEDIUM_RANGE == (2, 3)
    assert SPICE_MIN_SPICY == 3
    assert SPICE_MIN_VERY_SPICY == 4
    assert clamp_spice(9) == 5
    assert clamp_spice(-2) == 0
    assert format_spice_label(4) == "spice 4/5"
    assert extract_spice_constraints("mild dish") == (None, 1)
    assert extract_spice_constraints("mildly spicy dish") == (2, 3)
    assert extract_spice_constraints("spicy dish") == (3, None)
    assert extract_spice_constraints("very spicy dish") == (4, None)
    assert is_spiciest_request("spiciest option")
    assert is_sweet_request("something sweet")
    assert extract_relative_spice("same level") == "same"
    assert extract_relative_spice("more spicy") == "more"
    assert extract_relative_spice("less spicy") == "less"

    facts = AllowedFacts(
        restaurants={"spice kitchen 10"},
        dishes={"kadai paneer"},
        dish_spices={"kadai paneer": 4},
        prices={240},
        etas={24},
        raw_restaurants=[
            {
                "id": "R010",
                "name": "Spice Kitchen 10",
                "eta_minutes": 24,
                "matching_dishes": [
                    {
                        "id": "D104",
                        "name": "Kadai Paneer",
                        "price": 240,
                        "spice_level": 4,
                        "eta_minutes": 24,
                    }
                ],
            }
        ],
    )
    res = validate_reply_grounding("Kadai Paneer has spice 4 or 5.", facts)
    assert not res.ok
    assert any(v.startswith("ungrounded_spice_range:") for v in res.violations)


# ---------------------------------------------------------------------------
# 5. MCP contract: 8 tools, optional include_allergens & CartItemOut.spice_level
# ---------------------------------------------------------------------------


def test_mcp_contract_include_allergens_and_cart_spice_optional() -> None:
    c_none = CartItemOut(
        dish_id="D0001", name="Dal", unit_price=100, quantity=1, line_total=100, veg_type="veg"
    )
    assert c_none.spice_level is None
    assert "spice_level" in CartOutput.model_json_schema()["$defs"]["CartItemOut"]["properties"]

    tools = asyncio.run(mcp_server.list_tools())
    by_name = {t.name: t for t in tools}
    assert set(by_name.keys()) == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }
    search_props = by_name["search_restaurants"].input_schema["properties"]
    assert "include_allergens" in search_props
    assert "include_allergens_mode" in search_props
    assert by_name["search_restaurants"].input_schema.get("required") in (None, [])
    assert by_name["add_to_cart"].input_schema["required"] == ["dish_id"]
    assert by_name["preview_order"].input_schema.get("required") in (None, [])
    assert (
        "spice_level"
        in by_name["view_cart"].output_schema["$defs"]["CartItemOut"]["properties"]
    )
