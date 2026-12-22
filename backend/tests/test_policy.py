"""Exhaustive unit tests for pure policy.py, including a sweep over all 3,000 dishes."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from app.core.constants import ErrorCode
from app.core.errors import TwiggyError
from app.services.policy import (
    VALID_ALLERGENS,
    VALID_DIETS,
    blocking_allergens,
    check_budget_cap_or_raise,
    check_dish_allowed_or_raise,
    check_restaurant_open_or_raise,
    compute_eta_minutes,
    haversine_km,
    is_diet_allowed,
    is_dish_safe,
    is_within_open_hours,
    merge_allergens,
    validate_allergens,
    validate_diet,
)

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


@pytest.mark.parametrize("diet", sorted(VALID_DIETS))
def test_validate_diet_accepts_known(diet: str) -> None:
    assert validate_diet(diet) == diet
    assert validate_diet(f"  {diet.upper()} ") == diet


@pytest.mark.parametrize("bad", ["keto", "vegan", "halal", "", "pescatarian"])
def test_validate_diet_fails_closed(bad: str) -> None:
    with pytest.raises(TwiggyError) as exc:
        validate_diet(bad)
    assert exc.value.code == ErrorCode.INVALID_INPUT
    assert exc.value.status_code == 422


def test_validate_allergens_and_merge_tighten_only() -> None:
    assert validate_allergens(None) == []
    assert validate_allergens([]) == []
    assert validate_allergens(["Peanut", "dairy", "peanut"]) == ["dairy", "peanut"]
    assert merge_allergens(["peanut"], ["soy", "peanut"]) == ["peanut", "soy"]
    with pytest.raises(TwiggyError) as exc:
        validate_allergens(["peanut", "mango"])
    assert exc.value.code == ErrorCode.INVALID_INPUT


@pytest.mark.parametrize(
    ("diet", "veg_type", "jain", "expected"),
    [
        ("veg", "veg", False, True),
        ("veg", "veg", True, True),
        ("veg", "egg", False, False),
        ("veg", "nonveg", False, False),
        ("eggetarian", "veg", False, True),
        ("eggetarian", "egg", False, True),
        ("eggetarian", "nonveg", False, False),
        ("jain", "veg", True, True),
        ("jain", "veg", False, False),
        ("jain", "egg", True, False),
        ("jain", "nonveg", True, False),
        ("nonveg", "veg", False, True),
        ("nonveg", "egg", False, True),
        ("nonveg", "nonveg", False, True),
    ],
)
def test_diet_matrix(diet: str, veg_type: str, jain: bool, expected: bool) -> None:
    assert is_diet_allowed(diet, veg_type, jain) is expected


def test_allergen_blocking_and_raise() -> None:
    assert blocking_allergens(["dairy", "peanut"], ["peanut", "soy"]) == ["peanut"]
    assert blocking_allergens(["gluten"], ["peanut"]) == []

    with pytest.raises(TwiggyError) as exc:
        check_dish_allowed_or_raise(
            dish_name="Peanut Noodles",
            diet="veg",
            forbidden_allergens=["peanut"],
            dish_veg_type="veg",
            jain_friendly=False,
            dish_allergens=["peanut", "soy"],
        )
    assert exc.value.code == ErrorCode.ALLERGEN_BLOCKED

    with pytest.raises(TwiggyError) as exc2:
        check_dish_allowed_or_raise(
            dish_name="Chicken Curry",
            diet="veg",
            forbidden_allergens=[],
            dish_veg_type="nonveg",
            jain_friendly=False,
            dish_allergens=[],
        )
    assert exc2.value.code == ErrorCode.DIET_BLOCKED


def test_haversine_and_eta_calculation() -> None:
    # Zero distance -> travel time 0
    assert haversine_km(12.97, 77.59, 12.97, 77.59) == pytest.approx(0.0, abs=1e-6)
    assert (
        compute_eta_minutes(
            max_prep_minutes=20,
            rest_lat=12.97,
            rest_lng=77.59,
            user_lat=12.97,
            user_lng=77.59,
        )
        == 20
    )
    # Known approx distance (~11.1 km for 0.1 deg latitude) -> ceil(11.12 / 25 * 60) = 27 min
    eta = compute_eta_minutes(
        max_prep_minutes=15,
        rest_lat=12.90,
        rest_lng=77.59,
        user_lat=13.00,
        user_lng=77.59,
    )
    assert eta == 15 + 27


@pytest.mark.parametrize(
    ("hours", "hh", "mm", "expected"),
    [
        ("10:00-23:00", 10, 0, True),
        ("10:00-23:00", 15, 30, True),
        ("10:00-23:00", 22, 59, True),
        ("10:00-23:00", 23, 0, False),
        ("10:00-23:00", 9, 59, False),
        ("18:00-02:00", 18, 0, True),
        ("18:00-02:00", 23, 30, True),
        ("18:00-02:00", 0, 0, True),
        ("18:00-02:00", 1, 59, True),
        ("18:00-02:00", 2, 0, False),
        ("18:00-02:00", 12, 0, False),
        ("bad-range", 12, 0, False),
    ],
)
def test_open_hours_including_overnight_wrap(
    hours: str,
    hh: int,
    mm: int,
    expected: bool,
) -> None:
    dt = datetime(2026, 12, 22, hh, mm)
    assert is_within_open_hours(hours, dt) is expected


def test_restaurant_open_and_budget_cap() -> None:
    with pytest.raises(TwiggyError) as exc:
        check_restaurant_open_or_raise(
            restaurant_name="Closed Place",
            is_open=False,
            open_hours="10:00-23:00",
            enforce_open_hours=False,
        )
    assert exc.value.code == ErrorCode.RESTAURANT_CLOSED

    # Open restaurant with enforce_open_hours=False passes even at 04:00
    check_restaurant_open_or_raise(
        restaurant_name="Open Place",
        is_open=True,
        open_hours="10:00-23:00",
        enforce_open_hours=False,
        now_dt=datetime(2026, 12, 22, 4, 0),
    )

    # Same restaurant blocked when enforce_open_hours=True
    with pytest.raises(TwiggyError) as exc2:
        check_restaurant_open_or_raise(
            restaurant_name="Open Place",
            is_open=True,
            open_hours="10:00-23:00",
            enforce_open_hours=True,
            now_dt=datetime(2026, 12, 22, 4, 0),
        )
    assert exc2.value.code == ErrorCode.RESTAURANT_CLOSED

    check_budget_cap_or_raise(300, 300)
    check_budget_cap_or_raise(5000, None)
    with pytest.raises(TwiggyError) as exc3:
        check_budget_cap_or_raise(301, 300)
    assert exc3.value.code == ErrorCode.OVER_BUDGET_CAP


def test_sweep_all_3000_dishes() -> None:
    """Verify policy.py invariants across every single dish in data/dishes.json."""
    dishes = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
    assert len(dishes) == 3000

    for d in dishes:
        # Every dish allergen in the dataset must be in the closed enum
        for a in d["allergens"]:
            assert a in VALID_ALLERGENS, f"Unknown allergen {a} in {d['id']}"

        # Nonveg with no allergens allows all 3,000 dishes
        assert is_dish_safe(
            diet="nonveg",
            forbidden_allergens=[],
            dish_veg_type=d["veg_type"],
            jain_friendly=d["jain_friendly"],
            dish_allergens=d["allergens"],
        )

        # Jain never allows non-jain or non-veg
        jain_ok = is_dish_safe(
            diet="jain",
            forbidden_allergens=[],
            dish_veg_type=d["veg_type"],
            jain_friendly=d["jain_friendly"],
            dish_allergens=d["allergens"],
        )
        assert jain_ok == (d["veg_type"] == "veg" and bool(d["jain_friendly"]))

        # Veg never allows egg or nonveg
        veg_ok = is_dish_safe(
            diet="veg",
            forbidden_allergens=[],
            dish_veg_type=d["veg_type"],
            jain_friendly=d["jain_friendly"],
            dish_allergens=d["allergens"],
        )
        assert veg_ok == (d["veg_type"] == "veg")

        # Eggetarian never allows nonveg
        egg_ok = is_dish_safe(
            diet="eggetarian",
            forbidden_allergens=[],
            dish_veg_type=d["veg_type"],
            jain_friendly=d["jain_friendly"],
            dish_allergens=d["allergens"],
        )
        assert egg_ok == (d["veg_type"] in {"veg", "egg"})

        # Excluding any allergen present in the dish always blocks it
        for a in d["allergens"]:
            assert not is_dish_safe(
                diet="nonveg",
                forbidden_allergens=[a],
                dish_veg_type=d["veg_type"],
                jain_friendly=d["jain_friendly"],
                dish_allergens=d["allergens"],
            )
