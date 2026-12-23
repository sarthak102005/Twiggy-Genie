"""Task B tests: quantity stepper mode='set', stale confirmation rejection, ETA consistency."""

import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.models import Base
from app.db.session import get_engine, get_session_factory
from app.main import app
from scripts.seed import seed_database


def test_stepper_mode_set_invalidates_old_confirmation_and_keeps_eta_consistent(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "taskb.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ["SIM_SPEED"] = "1.0"
    get_settings.cache_clear()
    get_engine.cache_clear()
    Base.metadata.create_all(bind=get_engine())
    with get_session_factory()() as db:
        seed_database(db)

    client = TestClient(app)
    tok = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {tok}"}

    # 1. Add D0001 qty=1 and preview
    c1 = client.post("/api/cart", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    assert c1.status_code == 200
    assert c1.json()["version"] == 2
    p1 = client.post("/api/cart/preview", headers=headers, json={})
    assert p1.status_code == 200
    old_cid = p1.json()["confirmation_id"]

    # 2. Stepper "+" -> mode="set", quantity=2
    c2 = client.post(
        "/api/cart",
        headers=headers,
        json={"dish_id": "D0001", "quantity": 2, "mode": "set"},
    )
    assert c2.status_code == 200
    assert c2.json()["items"][0]["quantity"] == 2
    assert c2.json()["version"] == 3

    # 3. Old confirmation_id MUST be rejected with CART_CHANGED
    stale = client.post("/api/orders", headers=headers, json={"confirmation_id": old_cid})
    assert stale.status_code == 409
    assert stale.json()["code"] == "CART_CHANGED"

    # 4. Fresh preview + place -> consistent eta_minutes across preview, order, and tracking
    p2 = client.post("/api/cart/preview", headers=headers, json={})
    assert p2.status_code == 200
    preview_eta = p2.json()["eta_minutes"]
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": p2.json()["confirmation_id"]},
    )
    assert placed.status_code == 201
    assert placed.json()["eta_minutes"] == preview_eta

    tracked = client.get(f"/api/orders/{placed.json()['order_id']}", headers=headers)
    assert tracked.status_code == 200
    assert tracked.json()["eta_minutes"] == preview_eta
    assert isinstance(tracked.json()["remaining_minutes"], int)

    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()
