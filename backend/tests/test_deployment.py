from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from backend.app.db.readiness import schema_ready


def test_readiness_matches_current_schema(client) -> None:
    assert client.get("/ready").json() == {"status": "ready"}


def test_readiness_rejects_wrong_revision(database: Engine) -> None:
    # The disposable database is shared across tests. Roll back the version edit.
    with Session(database) as session:
        session.execute(text("UPDATE alembic_version SET version_num='older'"))
        assert schema_ready(session) is False
        session.rollback()
        assert schema_ready(session) is True
