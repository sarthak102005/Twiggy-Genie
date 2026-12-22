"""Phase 1 tests: seed counts, auth, eval token, search, and cart guards."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.models import Base, Dish, Restaurant
from app.db.session import get_engine, get_session_factory
from app.main import app
from scripts.seed import seed_database


@pytest.fixture(scope="module")
def seeded_client(tmp_path_factory: pytest.TempPathFactory):
    db_path: Path = tmp_path_factory.mktemp("db") / "test.db"
    import os

    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()

    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        r1, d1 = seed_database(db)
        assert r1 == 120
        assert d1 == 3000
        # Verify idempotency
        r2, d2 = seed_database(db)
        assert r2 == 120
        assert d2 == 3000
        assert db.scalar(select(func.count()).select_from(Restaurant)) == 120
        assert db.scalar(select(func.count()).select_from(Dish)) == 3000
        assert db.get(Restaurant, "R001") is not None
        assert db.get(Dish, "D0001") is not None

    yield TestClient(app)

    engine.dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def test_signup_login_profile_mcp_token_logout(seeded_client: TestClient) -> None:
    r = seeded_client.post(
        "/api/auth/signup",
        json={
            "email": "student@example.com",
            "password": "strong-password-123",
            "city": "Bengaluru",
            "address_text": "123 MG Road, Bengaluru",
            "diet": "veg",
            "allergens": ["peanut"],
            "default_budget": 300,
        },
    )
    assert r.status_code == 201
    data = r.json()
    assert data["email"] == "student@example.com"
    assert data["diet"] == "veg"
    assert data["allergens"] == ["peanut"]
    assert "twiggy_session" in r.cookies

    # Profile reachable via cookie
    prof = seeded_client.get("/api/me/profile")
    assert prof.status_code == 200
    assert prof.json()["default_budget"] == 300

    # Issue MCP token
    tok_resp = seeded_client.post("/api/me/mcp-token")
    assert tok_resp.status_code == 200
    mcp_token = tok_resp.json()["token"]
    assert len(mcp_token) >= 20

    # Update profile
    upd = seeded_client.put("/api/me/profile", json={"default_budget": 500})
    assert upd.status_code == 200
    assert upd.json()["default_budget"] == 500

    # Logout revokes session cookie
    lo = seeded_client.post("/api/auth/logout")
    assert lo.status_code == 200
    assert seeded_client.get("/api/me/profile").status_code == 401

    # Login again works
    li = seeded_client.post(
        "/api/auth/login",
        json={"email": "student@example.com", "password": "strong-password-123"},
    )
    assert li.status_code == 200
    assert seeded_client.get("/api/me/profile").status_code == 200

    # MCP bearer token still works independently
    me_bearer = seeded_client.get(
        "/api/me/profile",
        headers={"Authorization": f"Bearer {mcp_token}"},
    )
    assert me_bearer.status_code == 200


def test_eval_token_and_fail_closed_validation(seeded_client: TestClient) -> None:
    bad = seeded_client.post("/api/eval/token", json={"diet": "keto", "city": "Bengaluru"})
    assert bad.status_code == 422
    assert bad.json()["code"] == "INVALID_INPUT"

    bad_all = seeded_client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["mango"], "city": "Bengaluru"},
    )
    assert bad_all.status_code == 422

    ok = seeded_client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 300},
    )
    assert ok.status_code == 200
    token = ok.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    prof = seeded_client.get("/api/me/profile", headers=headers)
    assert prof.status_code == 200
    assert prof.json()["is_eval"] is True


def test_search_and_menu_never_leak_description_raw(seeded_client: TestClient) -> None:
    tok = seeded_client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    res = seeded_client.get("/api/restaurants", headers=headers)
    assert res.status_code == 200
    restaurants = res.json()["restaurants"]
    assert len(restaurants) > 0
    for r in restaurants:
        assert "description_raw" not in r
        assert "description" not in r
        assert r["subtitle"] == f"{r['cuisine']} in {r['city']}"
        assert r["city"] == "Bengaluru"
        assert len(r["matching_dishes"]) <= 3

    menu = seeded_client.get("/api/restaurants/R007/menu", headers=headers)
    assert menu.status_code == 200
    m = menu.json()
    assert "description_raw" not in m["restaurant"]
    assert "description" not in m["restaurant"]
    assert "hidden_count" in m


def test_cart_guards_and_versioning(seeded_client: TestClient) -> None:
    # Create an isolated nonveg user with no allergens in Bengaluru
    tok = seeded_client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 200},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    # Find an open restaurant in Bengaluru and a safe veg dish
    res = seeded_client.get("/api/restaurants", headers=headers).json()["restaurants"]
    open_rests = [r for r in res if r["is_open"]]
    assert len(open_rests) >= 2
    d1 = open_rests[0]["matching_dishes"][0]
    d2 = open_rests[1]["matching_dishes"][0]

    # Add first dish (starts cart v1 -> v2)
    c1 = seeded_client.post(
        "/api/cart",
        headers=headers,
        json={"dish_id": d1["id"], "quantity": 1},
    )
    assert c1.status_code == 200
    assert c1.json()["version"] == 2
    assert c1.json()["total"] == d1["price"]
    # Soft warning if over default budget
    if d1["price"] > 200:
        assert len(c1.json()["warnings"]) == 1

    # Different restaurant blocked without replace_cart=True
    diff = seeded_client.post(
        "/api/cart",
        headers=headers,
        json={"dish_id": d2["id"], "quantity": 1},
    )
    assert diff.status_code == 409
    assert diff.json()["code"] == "DIFFERENT_RESTAURANT"

    # Hard budget cap blocks adding more
    over = seeded_client.post(
        "/api/cart",
        headers=headers,
        json={"dish_id": d1["id"], "quantity": 5, "budget_cap": 100},
    )
    assert over.status_code == 400
    assert over.json()["code"] == "OVER_BUDGET_CAP"

    # Set to 0 removes item and clears restaurant_id
    rm = seeded_client.post(
        "/api/cart",
        headers=headers,
        json={"dish_id": d1["id"], "quantity": 0, "mode": "set"},
    )
    assert rm.status_code == 200
    assert rm.json()["items"] == []
    assert rm.json()["restaurant_id"] is None
    assert rm.json()["version"] == 3

    # Closed restaurant blocked
    with get_session_factory()() as db:
        closed_rest = db.scalar(select(Restaurant).where(Restaurant.is_open.is_(False)))
        assert closed_rest is not None
        closed_dish = db.scalar(select(Dish).where(Dish.restaurant_id == closed_rest.id))
        assert closed_dish is not None

    cl = seeded_client.post(
        "/api/cart",
        headers=headers,
        json={"dish_id": closed_dish.id, "quantity": 1},
    )
    assert cl.status_code == 400
    assert cl.json()["code"] == "RESTAURANT_CLOSED"
