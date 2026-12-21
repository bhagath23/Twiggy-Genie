from collections.abc import Iterator
import os
import secrets
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from backend.app.db.session import db_session
from backend.app.main import app


@pytest.fixture(scope="session")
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



