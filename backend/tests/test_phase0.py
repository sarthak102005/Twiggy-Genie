"""Phase 0 smoke tests for the FastAPI skeleton."""

from fastapi.testclient import TestClient

from app.main import app


def test_healthz_does_not_require_db() -> None:
    client = TestClient(app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "service": "twiggy-genie"}
    assert "X-Request-ID" in resp.headers


def test_api_status_reports_unconfigured_without_db_url(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "")
    from app.core.config import get_settings

    get_settings.cache_clear()
    client = TestClient(app)
    resp = client.get("/api/status")
    assert resp.status_code == 200
    assert resp.json() == {"status": "degraded", "db": "unconfigured"}
    get_settings.cache_clear()
