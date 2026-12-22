from sqlalchemy import Engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from fastapi.testclient import TestClient

from backend.app.db.readiness import schema_ready
from backend.app.db.session import db_session, direct_neon_url
from backend.app.main import app


def test_readiness_matches_current_schema(client) -> None:
    assert client.get("/ready").json() == {"status": "ready"}


def test_readiness_rejects_wrong_revision(database: Engine) -> None:
    # The disposable database is shared across tests. Roll back the version edit.
    with Session(database) as session:
        session.execute(text("UPDATE alembic_version SET version_num='older'"))
        assert schema_ready(session) is False
        session.rollback()
        assert schema_ready(session) is True


def test_direct_neon_url_preserves_tls_and_connection_fields() -> None:
    url = make_url(
        "postgresql://sample@ep-test-pooler.region.aws.neon.tech:5432/db"
        "?sslmode=verify-full&channel_binding=require"
    )
    normalized = direct_neon_url(url)
    assert normalized == url.set(host="ep-test.region.aws.neon.tech")
    assert direct_neon_url(normalized) == normalized
    other = url.set(host="ep-test-pooler.other.example")
    assert direct_neon_url(other) == other


def test_render_probe_host_does_not_bypass_readiness(monkeypatch) -> None:
    monkeypatch.setitem(app.dependency_overrides, db_session, lambda: None)
    with TestClient(app) as client:
        for ready, status in ((True, 200), (False, 503)):
            monkeypatch.setattr("backend.app.main.schema_ready", lambda db: ready)
            response = client.get("/ready", headers={"Host": "example.onrender.com", "X-Forwarded-Proto": "https"})
            assert response.status_code == status


def test_health_reports_only_valid_render_commit_sha(monkeypatch) -> None:
    with TestClient(app) as client:
        monkeypatch.setenv("RENDER_GIT_COMMIT", "a" * 40)
        response = client.get("/health")
        assert response.json() == {"status": "ok"}
        assert response.headers["X-Commit-SHA"] == "a" * 40
        monkeypatch.setenv("RENDER_GIT_COMMIT", "invalid-metadata")
        assert "X-Commit-SHA" not in client.get("/health").headers
