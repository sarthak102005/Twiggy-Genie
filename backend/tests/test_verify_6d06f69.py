"""Verification pass tests on 6d06f69: negation safety, cap explanation, ETA & enrichment."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from app.agent.constraints import extract_included_allergens, extract_session_constraints
from app.agent.graph import build_genie_graph
from app.agent.options_gate import OptionsContext, emit_options, load_catalog_index

# ---------------------------------------------------------------------------
# 1. Negation safety (tests first!)
# ---------------------------------------------------------------------------

_NEGATION_CASES: list[tuple[str, set[str]]] = [
    ("options that don't contain peanuts", {"peanut"}),
    ("which doesn't have dairy", {"dairy"}),
    ("not containing gluten", {"gluten"}),
    ("with no soy", {"soy"}),
    ("without gluten and dairy", {"gluten", "dairy"}),
    ("contains no nuts", {"tree_nut"}),
    ("gluten free", {"gluten"}),
    ("gluten nahi", {"gluten"}),
    ("bina dairy", {"dairy"}),
]


@pytest.mark.parametrize("message,expected_excluded", _NEGATION_CASES)
def test_negation_phrases_are_exclusions_never_inclusions(
    message: str, expected_excluded: set[str]
) -> None:
    inc, _ = extract_included_allergens(message)
    exc, _ = extract_session_constraints(message)

    assert inc == [], f"{message!r} wrongly parsed as inclusion: {inc}"
    assert expected_excluded.issubset(set(exc)), (
        f"{message!r} failed to exclude {expected_excluded}, got {exc}"
    )

    # Emit cards with those exclusions; assert every emitted card lacks the allergen(s).
    emitted: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    idx = load_catalog_index()
    pool = [{"dish_id": did, "eta_minutes": 20} for did in list(idx.keys())[:100]]
    ctx = OptionsContext(
        emit=emit,
        diet="veg",
        excluded_allergens=tuple(exc),
        required_allergens=tuple(inc),
        candidate_pool=pool,
        max_options=5,
        catalog_by_id=idx,
    )
    cards = asyncio.run(emit_options(ctx, pool))
    assert cards, f"{message!r}: expected safe cards"
    for c in cards:
        assert not (set(c["allergens"]) & expected_excluded), (
            f"{message!r}: card leaked excluded allergen: {c}"
        )


def test_contain_gluten_but_no_dairy_includes_gluten_excludes_dairy() -> None:
    msg = "contain gluten but no dairy"
    inc, mode = extract_included_allergens(msg)
    exc, _ = extract_session_constraints(msg)

    assert inc == ["gluten"]
    assert mode == "all"
    assert "dairy" in exc
    assert "gluten" not in exc

    emitted: list[list[dict[str, Any]]] = []

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    idx = load_catalog_index()
    pool = [{"dish_id": did, "eta_minutes": 20} for did in list(idx.keys())[:200]]
    ctx = OptionsContext(
        emit=emit,
        diet="veg",
        excluded_allergens=tuple(exc),
        required_allergens=tuple(inc),
        required_allergens_mode=mode,
        candidate_pool=pool,
        max_options=5,
        catalog_by_id=idx,
    )
    cards = asyncio.run(emit_options(ctx, pool))
    assert cards
    for c in cards:
        assert "gluten" in c["allergens"]
        assert "dairy" not in c["allergens"]


# ---------------------------------------------------------------------------
# 2. Cap-explanation path, swap-candidate path, and not-found-alternative path
# ---------------------------------------------------------------------------


def test_cap_explanation_shows_cheapest_over_limit_thalis() -> None:
    emitted: list[list[dict[str, Any]]] = []
    idx = load_catalog_index()
    thalis = sorted(
        [
            (did, m)
            for did, m in idx.items()
            if m["veg_type"] == "veg" and "thali" in m["name"].lower() and m["price"] > 300
        ],
        key=lambda p: p[1]["price"],
    )
    assert len(thalis) >= 3
    cheapest_price = thalis[0][1]["price"]

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    class _Mcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            if args.get("max_price") is not None:
                return False, {"restaurants": []}
            return False, {
                "restaurants": [
                    {
                        "id": m["restaurant_id"],
                        "name": m["restaurant_name"],
                        "cuisine": m["cuisine"],
                        "is_open": True,
                        "eta_minutes": 25,
                        "matching_dishes": [
                            {
                                "id": did,
                                "name": m["name"],
                                "price": m["price"],
                                "spice_level": m["spice_level"],
                                "rating": m["rating"],
                                "eta_minutes": 25,
                                "allergens": m["allergens"],
                            }
                        ],
                    }
                    for did, m in thalis[:4]
                ]
            }

    class _LLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("Cap explanation should not call LLM")

    graph = build_genie_graph(mcp_client=_Mcp(), llm_router=_LLM(), emit=emit)  # type: ignore[arg-type]
    out = asyncio.run(
        graph.ainvoke(
            {
                "user_text": "thali near me",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "budget_cap": 300,
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    reply = str(out.get("final_reply") or "")
    assert f"₹{cheapest_price}" in reply
    assert "₹300" in reply
    assert emitted and len(emitted[-1]) == 3
    for c in emitted[-1]:
        assert c["price"] > 300
        assert "thali" in c["name"].lower()


def test_swap_candidate_and_not_found_paths_emit_cards() -> None:
    idx = load_catalog_index()
    # Swap tied-candidate check: two identical-price milder paneer dishes in same restaurant.
    emitted_swap: list[list[dict[str, Any]]] = []

    async def emit_swap(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted_swap.append(list(data.get("options") or []))

    class _SwapMcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            if name == "get_menu":
                return False, {
                    "restaurant": {
                        "id": "R073",
                        "name": "Tadka Cafe 73",
                        "cuisine": "North Indian",
                    },
                    "dishes": [
                        {
                            "id": "D991",
                            "name": "Kadai Paneer",
                            "price": 270,
                            "spice_level": 4,
                            "rating": 4.2,
                            "eta_minutes": 25,
                            "veg_type": "veg",
                            "allergens": ["dairy"],
                        },
                        {
                            "id": "D992",
                            "name": "Paneer Butter Masala",
                            "price": 270,
                            "spice_level": 2,
                            "rating": 4.5,
                            "eta_minutes": 25,
                            "veg_type": "veg",
                            "allergens": ["dairy"],
                        },
                        {
                            "id": "D993",
                            "name": "Shahi Paneer",
                            "price": 270,
                            "spice_level": 2,
                            "rating": 4.5,
                            "eta_minutes": 25,
                            "veg_type": "veg",
                            "allergens": ["dairy"],
                        },
                    ],
                }
            return False, {}

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("Should not call LLM")

    swap_graph = build_genie_graph(mcp_client=_SwapMcp(), llm_router=_NoLLM(), emit=emit_swap)  # type: ignore[arg-type]
    asyncio.run(
        swap_graph.ainvoke(
            {
                "user_text": "swap the paneer for something less spicy",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "cart": {
                    "version": 1,
                    "restaurant_id": "R073",
                    "restaurant_name": "Tadka Cafe 73",
                    "total": 270,
                    "eta_minutes": 25,
                    "items": [
                        {
                            "dish_id": "D991",
                            "name": "Kadai Paneer",
                            "unit_price": 270,
                            "quantity": 1,
                            "line_total": 270,
                            "veg_type": "veg",
                            "spice_level": 4,
                            "allergens": ["dairy"],
                        }
                    ],
                },
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert emitted_swap and len(emitted_swap[-1]) == 2
    assert {c["dish_id"] for c in emitted_swap[-1]} == {"D992", "D993"}

    # Not-found alternative path check (multi-word dish miss fetches broader term alternatives)
    emitted_nf: list[list[dict[str, Any]]] = []
    biryani_id, biryani_dish = next(
        (did, m)
        for did, m in idx.items()
        if m["veg_type"] == "veg" and "biryani" in m["name"].lower()
    )

    async def emit_nf(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted_nf.append(list(data.get("options") or []))

    class _NFMcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            return False, {
                "restaurants": [
                    {
                        "id": biryani_dish["restaurant_id"],
                        "name": biryani_dish["restaurant_name"],
                        "cuisine": biryani_dish["cuisine"],
                        "is_open": True,
                        "eta_minutes": 22,
                        "matching_dishes": [
                            {
                                "id": biryani_id,
                                "name": biryani_dish["name"],
                                "price": biryani_dish["price"],
                                "spice_level": biryani_dish["spice_level"],
                                "rating": biryani_dish["rating"],
                                "eta_minutes": 22,
                                "allergens": biryani_dish["allergens"],
                            }
                        ],
                    }
                ]
            }

    nf_graph = build_genie_graph(mcp_client=_NFMcp(), llm_router=_NoLLM(), emit=emit_nf)  # type: ignore[arg-type]
    asyncio.run(
        nf_graph.ainvoke(
            {
                "user_text": "order paneer biryani",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Pune",
                "profile_allergens": [],
                "session_allergens": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    assert emitted_nf and emitted_nf[-1][0]["dish_id"] == biryani_id


# ---------------------------------------------------------------------------
# 3. ETA preservation, enrichment caching (0 DB queries), and spiciest timing
# ---------------------------------------------------------------------------


def test_eta_matches_search_result_and_enrichment_uses_cached_index() -> None:
    emitted: list[list[dict[str, Any]]] = []
    idx = load_catalog_index()
    sample = list(idx.items())[:5]
    raw_cards = [
        {"dish_id": did, "eta_minutes": 37 + i}
        for i, (did, _) in enumerate(sample)
    ]

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    # Confirm cache hits (0 extra loads / 0 DB queries per 5-card emit).
    info_before = load_catalog_index.cache_info()
    ctx = OptionsContext(
        emit=emit,
        diet="nonveg",
        candidate_pool=raw_cards,
        max_options=5,
    )
    final = asyncio.run(emit_options(ctx, raw_cards))
    info_after = load_catalog_index.cache_info()
    assert info_after.misses == info_before.misses  # 0 reloads / 0 DB queries
    assert len(final) == 5
    for i, card in enumerate(final):
        assert card["eta_minutes"] == 37 + i


def test_spiciest_turn_timing() -> None:
    emitted: list[list[dict[str, Any]]] = []
    idx = load_catalog_index()
    hot_dishes = [
        (did, m)
        for did, m in idx.items()
        if m["veg_type"] == "veg" and m["cuisine"].lower() != "desserts" and m["spice_level"] >= 4
    ][:5]

    async def emit(ev: str, data: dict[str, Any]) -> None:
        if ev == "options":
            emitted.append(list(data.get("options") or []))

    class _HotMcp:
        async def get_safe_tools_for_llm(self) -> list[dict[str, Any]]:
            return []

        async def call_tool(self, name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            return False, {
                "restaurants": [
                    {
                        "id": m["restaurant_id"],
                        "name": m["restaurant_name"],
                        "cuisine": m["cuisine"],
                        "is_open": True,
                        "eta_minutes": 25,
                        "matching_dishes": [
                            {
                                "id": did,
                                "name": m["name"],
                                "price": m["price"],
                                "spice_level": m["spice_level"],
                                "rating": m["rating"],
                                "eta_minutes": 25,
                                "allergens": m["allergens"],
                            }
                        ],
                    }
                    for did, m in hot_dishes
                ]
            }

    class _NoLLM:
        async def complete(self, **kwargs: Any) -> Any:
            raise AssertionError("spiciest path should not call LLM")

    graph = build_genie_graph(mcp_client=_HotMcp(), llm_router=_NoLLM(), emit=emit)  # type: ignore[arg-type]
    t0 = time.perf_counter()
    asyncio.run(
        graph.ainvoke(
            {
                "user_text": "spiciest veg dish",
                "confirm_pressed": False,
                "diet": "veg",
                "city": "Delhi",
                "profile_allergens": [],
                "session_allergens": [],
                "last_options": [],
                "tool_trace": [],
            }
        )
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert emitted and len(emitted[-1]) >= 1
    assert elapsed_ms < 2000
    print(f"\n[spiciest turn elapsed: {elapsed_ms:.1f} ms]")
