from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import json
import os
import secrets
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, create_engine, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from backend.app.auth.security import digest, hasher
from backend.app.db.session import db_session
from backend.app.main import app
from backend.app.models.entities import AccessToken, Dish, Restaurant, User
from scripts.seed import seed
from scripts.validate_dataset import DATA


@pytest.fixture(scope="module")
def database() -> Iterator[Engine]:
    password = secrets.token_urlsafe(32)
    env = {**os.environ, "POSTGRES_PASSWORD": password}
    container = subprocess.check_output([
        "docker", "run", "--rm", "-d", "-e", "POSTGRES_PASSWORD",
        "--tmpfs", "/var/lib/postgresql/data", "-p", "127.0.0.1::5432", "postgres:17"
    ], env=env, text=True).strip()
    try:
        port = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True)
        url = URL.create("postgresql+psycopg", username="postgres", password=password,
                         host="127.0.0.1", port=int(port.split(":")[-1]), database="postgres")
        for _ in range(60):
            if subprocess.run(["docker", "exec", container, "pg_isready", "-h", "127.0.0.1"],
                              stdout=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(0.5)
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True,
                       env={**env, "DATABASE_URL": url.render_as_string(hide_password=False)})
        target = create_engine(url, hide_parameters=True)
        try:
            yield target
        finally:
            target.dispose()
    finally:
        subprocess.run(["docker", "stop", container], check=True)


@pytest.fixture
def client(database: Engine) -> Iterator[TestClient]:
    def isolated_session() -> Iterator[Session]:
        with Session(database) as session:
            yield session
    app.dependency_overrides[db_session] = isolated_session
    try:
        with TestClient(app) as api:
            yield api
    finally:
        del app.dependency_overrides[db_session]


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_credentials(client: TestClient, database: Engine) -> None:
    credentials = {"email": "owner@example.org", "password": secrets.token_urlsafe(24)}
    created = client.post("/api/auth/register", json=credentials)
    assert created.status_code == 201 and set(created.json()) == {"token"}
    assert client.post("/api/auth/register", json=credentials).status_code == 409
    assert client.post("/api/auth/login", json={**credentials, "password": "incorrect-password"}).status_code == 401
    token = client.post("/api/auth/login", json=credentials).json()["token"]
    assert token != created.json()["token"]
    assert client.get("/api/auth/me", headers=bearer(token)).json()["email"] == credentials["email"]
    with Session(database) as db:
        user = db.scalar(select(User).where(User.email == credentials["email"]))
        assert user.password_hash.startswith("$argon2id$") and hasher.verify(user.password_hash, credentials["password"])
        record = db.get(AccessToken, digest(token))
        assert record.user_id == user.id and db.get(AccessToken, token) is None
        record.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    for headers in ({}, bearer(token), bearer(secrets.token_urlsafe(32))):
        assert client.get("/api/auth/me", headers=headers).status_code == 401
        assert client.get("/api/profile", headers=headers).status_code == 401
        assert client.patch("/api/profile", headers=headers, json={"budget": 99}).status_code == 401


PREFS = {"diet": "veg", "city": "Bengaluru", "budget": 500, "allergens": ["peanut"]}


def test_evaluation_and_isolation(client: TestClient) -> None:
    first, second = [bearer(client.post("/api/eval/token", json=PREFS).json()["token"]) for _ in range(2)]
    ids = [client.get("/api/auth/me", headers=h).json()["id"] for h in (first, second)]
    assert ids[0] != ids[1]
    original = client.get("/api/profile", headers=second).json()
    assert original == dict(PREFS, estimated=True, latitude=12.9716, longitude=77.5946, address=None)
    patch = {"city": "Pune", "address": "Test address", "latitude": 18.52, "longitude": 73.85,
             "allergens": [" Soy ", "soy"], "diet": "eggetarian", "budget": 650}
    result = client.patch("/api/profile", headers=first, json=patch)
    assert result.json() == dict(patch, estimated=False, allergens=["soy"])
    assert client.get("/api/profile", headers=second).json() == original
    for invalid in ({"budget": 0}, {"budget": 4.5}, {"city": "unknown"}, {"diet": "egg"},
                    {"allergens": ["unknown"]}, {"user_id": ids[1]}):
        assert client.patch("/api/profile", headers=first, json=invalid).status_code == 422
        assert client.post("/api/eval/token", json=PREFS | invalid).status_code == 422


def test_seed(database: Engine) -> None:
    for _ in range(2):
        assert seed(database) == {"restaurants": 120, "dishes": 3000}
    with Session(database) as db:
        for model in (Restaurant, Dish):
            rows = json.loads((DATA / f"{model.__tablename__}.json").read_text(encoding="utf-8"))
            actual = {row.id: row for row in db.scalars(select(model))}
            assert actual.keys() == {row["id"] for row in rows}
            for row in rows:
                assert all(getattr(actual[row["id"]], k) == v for k, v in row.items() if k != "description")
