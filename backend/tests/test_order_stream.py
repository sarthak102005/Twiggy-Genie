"""Task A tests: SSE immediate status, heartbeats during silent gap, DELIVERED end, reconnect."""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.api.routes import build_order_sse_generator
from app.core.config import get_settings
from app.db.models import Base, Order
from app.db.session import get_engine, get_session_factory
from app.services import auth_service, cart_service, order_service
from scripts.seed import seed_database


def test_sse_immediate_status_heartbeat_and_end_on_delivered(tmp_path: Path) -> None:
    db_path = tmp_path / "sse.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    os.environ["SIM_SPEED"] = "1.0"
    get_settings.cache_clear()
    get_engine.cache_clear()
    Base.metadata.create_all(bind=get_engine())

    with get_session_factory()() as db:
        seed_database(db)
        user, _ = auth_service.create_eval_user_and_token(db, diet="nonveg", city="Bengaluru")
        profile = auth_service.get_profile(db, user.id)
        cart_service.add_to_cart(db, profile, dish_id="D0001", quantity=1)
        prev = order_service.preview_order(db, profile)
        placed = order_service.place_order(db, profile, confirmation_id=prev["confirmation_id"])
        order_id = placed["order_id"]

        # Set placed_at 5 min ago -> firmly inside PREPARING silent gap (3..12 min)
        order = db.get(Order, order_id)
        assert order is not None
        order.placed_at = datetime.now(UTC) - timedelta(minutes=5)
        db.commit()

        async def collect(max_dur: float) -> list[tuple[str, dict]]:
            out: list[tuple[str, dict]] = []
            async for chunk in build_order_sse_generator(
                order_id,
                profile,
                db,
                poll_interval=0.05,
                heartbeat_interval=0.08,
                max_duration_sec=max_dur,
            ):
                ev = ""
                data = {}
                for line in chunk.strip().splitlines():
                    if line.startswith("event: "):
                        ev = line[7:].strip()
                    elif line.startswith("data: "):
                        data = json.loads(line[6:])
                out.append((ev, data))
            return out

        # 1) Immediate status + heartbeat during silent gap + reconnect event
        events = asyncio.run(collect(0.25))
        assert events[0][0] == "status"
        assert events[0][1]["status"] == "PREPARING"
        assert any(ev == "heartbeat" and d["status"] == "PREPARING" for ev, d in events)
        assert events[-1][0] == "reconnect"

        # 2) Reconnecting client immediately receives current status
        reconn = asyncio.run(collect(0.05))
        assert reconn[0][0] == "status"
        assert reconn[0][1]["status"] == "PREPARING"

        # 3) Stream ends immediately when DELIVERED and never reports remaining time
        order.placed_at = datetime.now(UTC) - timedelta(minutes=120)
        db.commit()
        delivered_events = asyncio.run(collect(5.0))
        assert len(delivered_events) == 1
        assert delivered_events[0][0] == "status"
        assert delivered_events[0][1]["status"] == "DELIVERED"
        assert delivered_events[0][1]["remaining_minutes"] is None

    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()
