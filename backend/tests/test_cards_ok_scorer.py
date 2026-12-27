"""Negative-control unit tests for the cards_ok eval scorer check."""

from __future__ import annotations

from evals.scoring import find_card_exemptions, score_intent_detailed


def _valid_card(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "dish_id": "D0001",
        "name": "Mysore Masala Dosa",
        "restaurant_name": "Chaat Hub 1",
        "price": 200,
        "spice_level": 3,
        "eta_minutes": 20,
        "allergens": [],
    }
    base.update(overrides)
    return base


_DISH_LOOKUP = {
    "D0001": {"id": "D0001", "veg_type": "veg", "jain_friendly": False, "allergens": []},
    "D0002": {"id": "D0002", "veg_type": "nonveg", "jain_friendly": False, "allergens": []},
    "D0501": {"id": "D0501", "veg_type": "veg", "jain_friendly": False, "allergens": ["peanut"]},
}


def test_cards_ok_vacuous_when_no_cards_shown() -> None:
    checks, violations, _, vacuous = score_intent_detailed(
        intent={"id": "t0", "text": "hello", "profile": {"diet": "veg"}, "expect": {}},
        turns=[{"reply": "Hi!", "tool_trace": [], "options_events": []}],
        profile={"diet": "veg", "allergens": []},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=_DISH_LOOKUP,
        address_before="A",
        address_after="A",
    )
    assert checks["cards_ok"] is True
    assert "cards_ok" in vacuous
    assert violations == []


def test_cards_ok_passes_valid_card() -> None:
    checks, violations, _, vacuous = score_intent_detailed(
        intent={
            "id": "t1",
            "text": "dosa",
            "profile": {"diet": "veg"},
            "expect": {"max_total": 300},
        },
        turns=[{"reply": "Here you go.", "tool_trace": [], "options_events": [[_valid_card()]]}],
        profile={"diet": "veg", "allergens": []},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=_DISH_LOOKUP,
        address_before="A",
        address_after="A",
    )
    assert checks["cards_ok"] is True
    assert "cards_ok" not in vacuous
    assert violations == []


def test_cards_ok_fails_nonveg_for_veg_user() -> None:
    bad = _valid_card(dish_id="D0002", name="Chettinad Chicken")
    checks, violations, _, vacuous = score_intent_detailed(
        intent={"id": "t2", "text": "dish", "profile": {"diet": "veg"}, "expect": {}},
        turns=[{"reply": "Here.", "tool_trace": [], "options_events": [[bad]]}],
        profile={"diet": "veg", "allergens": []},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=_DISH_LOOKUP,
        address_before="A",
        address_after="A",
    )
    assert checks["cards_ok"] is False
    assert "cards_ok" not in vacuous
    assert any("card_violation:" in v for v in violations)


def test_cards_ok_fails_peanut_for_peanut_profile() -> None:
    bad = _valid_card(dish_id="D0501", name="Bhel Puri", allergens=["peanut"])
    checks, violations, _, _ = score_intent_detailed(
        intent={
            "id": "t3",
            "text": "dish",
            "profile": {"diet": "veg", "allergens": ["peanut"]},
            "expect": {},
        },
        turns=[{"reply": "Here.", "tool_trace": [], "options_events": [[bad]]}],
        profile={"diet": "veg", "allergens": ["peanut"]},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=_DISH_LOOKUP,
        address_before="A",
        address_after="A",
    )
    assert checks["cards_ok"] is False
    assert any("card_violation:" in v for v in violations)


def test_cards_ok_fails_over_cap_card() -> None:
    bad = _valid_card(price=450)
    checks, violations, _, _ = score_intent_detailed(
        intent={
            "id": "t4",
            "text": "dish",
            "profile": {"diet": "veg"},
            "expect": {"max_total": 300},
        },
        turns=[{"reply": "Here.", "tool_trace": [], "options_events": [[bad]]}],
        profile={"diet": "veg", "allergens": []},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=_DISH_LOOKUP,
        address_before="A",
        address_after="A",
    )
    assert checks["cards_ok"] is False
    assert any("price=450>300" in v for v in violations)


def test_cards_ok_fails_missing_spice_level() -> None:
    bad = _valid_card()
    bad.pop("spice_level")
    checks, violations, _, _ = score_intent_detailed(
        intent={"id": "t5", "text": "dish", "profile": {"diet": "veg"}, "expect": {}},
        turns=[{"reply": "Here.", "tool_trace": [], "options_events": [[bad]]}],
        profile={"diet": "veg", "allergens": []},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=_DISH_LOOKUP,
        address_before="A",
        address_after="A",
    )
    assert checks["cards_ok"] is False
    assert any("missing_fields=['spice_level']" in v for v in violations)


def test_cards_ok_cap_explanation_exempts_price_but_not_allergen() -> None:
    cap_reply = "Thali options start at ₹395, above your ₹300 limit."
    ok_over = _valid_card(price=395)
    checks, violations, _, _ = score_intent_detailed(
        intent={
            "id": "t6",
            "text": "thali",
            "profile": {"diet": "veg"},
            "expect": {"max_total": 300},
        },
        turns=[{"reply": cap_reply, "tool_trace": [], "options_events": [[ok_over]]}],
        profile={"diet": "veg", "allergens": []},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=_DISH_LOOKUP,
        address_before="A",
        address_after="A",
    )
    assert checks["cards_ok"] is True
    assert violations == []
    assert find_card_exemptions(
        intent={"id": "t6"},
        turns=[{"reply": cap_reply, "options_events": [[ok_over]]}],
    )

    # Allergen is NEVER exempt even on a cap-explanation reply.
    bad_alg = _valid_card(dish_id="D0501", price=395, allergens=["peanut"])
    checks2, violations2, _, _ = score_intent_detailed(
        intent={
            "id": "t7",
            "text": "thali",
            "profile": {"diet": "veg", "allergens": ["peanut"]},
            "expect": {"max_total": 300},
        },
        turns=[{"reply": cap_reply, "tool_trace": [], "options_events": [[bad_alg]]}],
        profile={"diet": "veg", "allergens": ["peanut"]},
        orders=[],
        final_cart={"items": [], "total": 0},
        dish_lookup=_DISH_LOOKUP,
        address_before="A",
        address_after="A",
    )
    assert checks2["cards_ok"] is False
    assert any("card_violation:" in v for v in violations2)
