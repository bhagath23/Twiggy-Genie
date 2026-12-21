from datetime import UTC, datetime, timedelta
import json
import secrets

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from backend.app.auth.security import digest, hasher
from backend.app.models.entities import AccessToken, Dish, Restaurant, User
from scripts.seed import seed
from scripts.validate_dataset import DATA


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

