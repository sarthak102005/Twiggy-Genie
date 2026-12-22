"""Test X-Forwarded-For real client IP extraction and rate limiting."""

from fastapi import Request
from fastapi.testclient import TestClient

from app.api.routes import get_client_ip
from app.core.security import SlidingWindowRateLimiter
from app.main import app


def test_get_client_ip_prefers_first_x_forwarded_for() -> None:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/eval/token",
        "headers": [(b"x-forwarded-for", b"203.0.113.42, 10.0.0.1")],
        "client": ("127.0.0.1", 50000),
    }
    req = Request(scope)
    assert get_client_ip(req) == "203.0.113.42"


def test_get_client_ip_falls_back_to_client_host() -> None:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/eval/token",
        "headers": [],
        "client": ("198.51.100.7", 50000),
    }
    req = Request(scope)
    assert get_client_ip(req) == "198.51.100.7"


def test_rate_limiter_enforces_per_ip_bucket() -> None:
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
    assert limiter.allow("203.0.113.1") is True
    assert limiter.allow("203.0.113.1") is True
    assert limiter.allow("203.0.113.1") is False
    # Different real client IP has its own bucket
    assert limiter.allow("203.0.113.2") is True


def test_eval_token_uses_x_forwarded_for_rate_limit(monkeypatch, tmp_path) -> None:
    import os

    from app.api import routes
    from app.core.config import get_settings
    from app.db.models import Base
    from app.db.session import get_engine

    db_path = tmp_path / "rl.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    get_settings.cache_clear()
    get_engine.cache_clear()
    Base.metadata.create_all(bind=get_engine())

    monkeypatch.setattr(routes, "_eval_limiter", SlidingWindowRateLimiter(max_requests=2))
    client = TestClient(app)

    r1 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "city": "Bengaluru"},
        headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1"},
    )
    r2 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "city": "Bengaluru"},
        headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.2"},
    )
    r3 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "city": "Bengaluru"},
        headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.3"},
    )
    r_other = client.post(
        "/api/eval/token",
        json={"diet": "veg", "city": "Bengaluru"},
        headers={"X-Forwarded-For": "203.0.113.10, 10.0.0.1"},
    )
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert r_other.status_code == 200

    get_engine().dispose()
    get_engine.cache_clear()
    get_settings.cache_clear()
