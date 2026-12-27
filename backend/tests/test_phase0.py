"""Phase 0 smoke tests for the FastAPI skeleton."""

from fastapi.testclient import TestClient

from app.main import app


def test_healthz_does_not_require_db() -> None:
    client = TestClient(app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "twiggy-genie"
    assert "commit" in data and isinstance(data["commit"], str)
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


def test_spa_fallback_never_shadows_api_mcp_or_healthz() -> None:
    client = TestClient(app)
    assert client.get("/healthz").status_code == 200
    assert client.head("/healthz").status_code == 200
    assert client.get("/api/nonexistent").status_code == 404
    assert client.get("/mcp/nonexistent").status_code in {401, 404}
