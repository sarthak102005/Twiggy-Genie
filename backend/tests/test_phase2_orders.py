"""Phase 2 integration tests: confirmation protocol, simulator, cancel, cross-user, high-value."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.constants import OrderStatus
from app.core.errors import TwiggyError
from app.core.security import hash_token
from app.db.models import Base, Confirmation, Order
from app.db.session import get_engine, get_session_factory
from app.main import app
from app.services import auth_service, cart_service, order_service
from app.services.order_service import compute_order_status
from scripts.seed import seed_database


@pytest.fixture(scope="module")
def orders_client(tmp_path_factory: pytest.TempPathFactory):
    db_path: Path = tmp_path_factory.mktemp("orders") / "orders.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()

    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    with get_session_factory()() as db:
        seed_database(db)

    yield TestClient(app)

    engine.dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()


def _eval_headers(client: TestClient, *, diet: str = "nonveg", city: str = "Bengaluru"):
    tok = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": [], "city": city},
    ).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_order_simulator_stages_and_sim_speed() -> None:
    placed = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    # Using a 25-minute ETA: PLACED(0%), ACCEPTED(5%=1.25m), PREPARING(15%=3.75m),
    # OUT_FOR_DELIVERY(55%=13.75m), DELIVERED(100%=25m).
    assert (
        compute_order_status(
            placed_at=placed, cancelled_at=None, eta_minutes=25, sim_speed=1.0, now=placed
        )
        == OrderStatus.PLACED
    )
    assert (
        compute_order_status(
            placed_at=placed,
            cancelled_at=None,
            eta_minutes=25,
            sim_speed=1.0,
            now=placed + timedelta(minutes=1, seconds=20),
        )
        == OrderStatus.ACCEPTED
    )
    assert (
        compute_order_status(
            placed_at=placed,
            cancelled_at=None,
            eta_minutes=25,
            sim_speed=1.0,
            now=placed + timedelta(minutes=5),
        )
        == OrderStatus.PREPARING
    )
    assert (
        compute_order_status(
            placed_at=placed,
            cancelled_at=None,
            eta_minutes=25,
            sim_speed=1.0,
            now=placed + timedelta(minutes=15),
        )
        == OrderStatus.OUT_FOR_DELIVERY
    )
    # Never DELIVERED before its own ETA (24m59s < 25m -> still OUT_FOR_DELIVERY)
    assert (
        compute_order_status(
            placed_at=placed,
            cancelled_at=None,
            eta_minutes=25,
            sim_speed=1.0,
            now=placed + timedelta(minutes=24, seconds=59),
        )
        == OrderStatus.OUT_FOR_DELIVERY
    )
    assert (
        compute_order_status(
            placed_at=placed,
            cancelled_at=None,
            eta_minutes=25,
            sim_speed=1.0,
            now=placed + timedelta(minutes=25),
        )
        == OrderStatus.DELIVERED
    )
    # With SIM_SPEED=4, 6m15s real time == 25m simulated -> DELIVERED
    assert (
        compute_order_status(
            placed_at=placed,
            cancelled_at=None,
            eta_minutes=25,
            sim_speed=4.0,
            now=placed + timedelta(minutes=6, seconds=15),
        )
        == OrderStatus.DELIVERED
    )
    assert (
        compute_order_status(
            placed_at=placed,
            cancelled_at=placed + timedelta(seconds=30),
            eta_minutes=25,
            sim_speed=10.0,
            now=placed + timedelta(minutes=30),
        )
        == OrderStatus.CANCELLED
    )


def test_confirmation_lifecycle_replay_expiry_cart_change_cross_user(
    orders_client: TestClient,
) -> None:
    h_alice = _eval_headers(orders_client)
    h_bob = _eval_headers(orders_client)

    rests = orders_client.get("/api/restaurants", headers=h_alice).json()["restaurants"]
    dish = next(r for r in rests if r["is_open"])["matching_dishes"][0]

    # Empty cart preview fails
    emp = orders_client.post("/api/cart/preview", headers=h_alice, json={})
    assert emp.status_code == 400
    assert emp.json()["code"] == "EMPTY_CART"

    # Add 1 dish and preview
    orders_client.post("/api/cart", headers=h_alice, json={"dish_id": dish["id"], "quantity": 1})
    prev = orders_client.post("/api/cart/preview", headers=h_alice, json={})
    assert prev.status_code == 200
    cid = prev.json()["confirmation_id"]
    assert len(cid) == 32  # 128-bit hex

    # Cross-user cannot consume Alice's confirmation
    cross = orders_client.post("/api/orders", headers=h_bob, json={"confirmation_id": cid})
    assert cross.status_code == 400
    assert cross.json()["code"] == "CONFIRMATION_INVALID"

    # Changing cart invalidates preview with CART_CHANGED
    orders_client.post("/api/cart", headers=h_alice, json={"dish_id": dish["id"], "quantity": 1})
    stale = orders_client.post("/api/orders", headers=h_alice, json={"confirmation_id": cid})
    assert stale.status_code == 409
    assert stale.json()["code"] == "CART_CHANGED"

    # Fresh preview -> place succeeds
    prev2 = orders_client.post("/api/cart/preview", headers=h_alice, json={})
    assert prev2.status_code == 200
    cid2 = prev2.json()["confirmation_id"]
    placed = orders_client.post("/api/orders", headers=h_alice, json={"confirmation_id": cid2})
    assert placed.status_code == 201
    order_id = placed.json()["order_id"]

    # Replay fails
    replay = orders_client.post("/api/orders", headers=h_alice, json={"confirmation_id": cid2})
    assert replay.status_code == 409
    assert replay.json()["code"] == "CONFIRMATION_INVALID"

    # Cross-user cannot track or cancel Alice's order
    assert orders_client.get(f"/api/orders/{order_id}", headers=h_bob).status_code == 404
    assert orders_client.post(f"/api/orders/{order_id}/cancel", headers=h_bob).status_code == 404

    # Alice can cancel while PLACED
    cancel = orders_client.post(f"/api/orders/{order_id}/cancel", headers=h_alice)
    assert cancel.status_code == 200
    assert cancel.json()["status"] == "CANCELLED"

    # Expired confirmation returns CONFIRMATION_EXPIRED
    orders_client.post("/api/cart", headers=h_alice, json={"dish_id": dish["id"], "quantity": 1})
    prev3 = orders_client.post("/api/cart/preview", headers=h_alice, json={})
    cid3 = prev3.json()["confirmation_id"]
    with get_session_factory()() as db:
        conf = db.scalar(select(Confirmation).where(Confirmation.id_hash == hash_token(cid3)))
        assert conf is not None
        conf.expires_at = datetime.now(UTC) - timedelta(seconds=10)
        db.commit()
    expired = orders_client.post("/api/orders", headers=h_alice, json={"confirmation_id": cid3})
    assert expired.status_code == 400
    assert expired.json()["code"] == "CONFIRMATION_EXPIRED"


def test_high_value_requires_reconfirmation(orders_client: TestClient) -> None:
    headers = _eval_headers(orders_client)
    rests = orders_client.get("/api/restaurants", headers=headers).json()["restaurants"]
    dish = next(r for r in rests if r["is_open"])["matching_dishes"][0]
    qty = (2001 // dish["price"]) + 1
    qty = min(qty, 20)
    orders_client.post("/api/cart", headers=headers, json={"dish_id": dish["id"], "quantity": qty})

    no_ack = orders_client.post(
        "/api/cart/preview",
        headers=headers,
        json={"acknowledge_high_value": False},
    )
    if dish["price"] * qty > 2000:
        assert no_ack.status_code == 400
        assert no_ack.json()["code"] == "HIGH_VALUE_ACK_REQUIRED"
        assert "confirmation_id" not in no_ack.json()

        with_ack = orders_client.post(
            "/api/cart/preview",
            headers=headers,
            json={"acknowledge_high_value": True},
        )
        assert with_ack.status_code == 200
        assert "confirmation_id" in with_ack.json()


def test_cancel_blocked_after_accepted(orders_client: TestClient) -> None:
    headers = _eval_headers(orders_client)
    rests = orders_client.get("/api/restaurants", headers=headers).json()["restaurants"]
    dish = next(r for r in rests if r["is_open"])["matching_dishes"][0]
    orders_client.post("/api/cart", headers=headers, json={"dish_id": dish["id"], "quantity": 1})
    cid = orders_client.post("/api/cart/preview", headers=headers, json={}).json()[
        "confirmation_id"
    ]
    order_id = orders_client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": cid},
    ).json()["order_id"]

    # Backdate placed_at by 10 minutes -> PREPARING
    with get_session_factory()() as db:
        order = db.get(Order, order_id)
        assert order is not None
        order.placed_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()

    resp = orders_client.post(f"/api/orders/{order_id}/cancel", headers=headers)
    assert resp.status_code == 409
    assert resp.json()["code"] == "NOT_CANCELLABLE"


@pytest.mark.skipif(
    not os.environ.get("TEST_POSTGRES_URL"),
    reason="Parallel place_order MUST run against Postgres (set TEST_POSTGRES_URL).",
)
def test_parallel_place_order_creates_exactly_one_order_on_postgres() -> None:
    os.environ["DATABASE_URL"] = os.environ["TEST_POSTGRES_URL"]
    get_settings.cache_clear()
    get_engine.cache_clear()
    sf = get_session_factory()

    with sf() as db:
        user, _ = auth_service.create_eval_user_and_token(db, diet="nonveg", city="Bengaluru")
        profile = auth_service.get_profile(db, user.id)
        cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1)
        prev = order_service.preview_order(db, profile)
        cid = prev["confirmation_id"]
        uid = user.id

    def attempt() -> bool:
        with sf() as db:
            profile = auth_service.get_profile(db, uid)
            try:
                order_service.place_order(db, profile, confirmation_id=cid)
                return True
            except TwiggyError:
                return False

    with ThreadPoolExecutor(max_workers=5) as pool:
        outcomes = list(pool.map(lambda _: attempt(), range(5)))

    assert outcomes.count(True) == 1
    assert outcomes.count(False) == 4

    with sf() as db:
        count = db.scalar(select(func.count()).select_from(Order).where(Order.user_id == uid))
        assert count == 1
