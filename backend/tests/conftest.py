from collections.abc import Iterator
from contextlib import contextmanager
import os
import secrets
import subprocess
import sys
import time

from fastapi.testclient import TestClient
import pytest
from dotenv import dotenv_values
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from backend.app.db.session import db_session
from backend.app.main import app


@pytest.fixture(scope="session")
def database() -> Iterator[Engine]:
    if os.getenv("TWIGGY_TEST_LOCAL_POSTGRES") == "1":
        with local_test_database() as target:
            yield target
        return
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


@contextmanager
def local_test_database() -> Iterator[Engine]:
    """Use a new disposable database on loopback when Docker CLI is unavailable."""
    values = dotenv_values(".env", interpolate=False)
    url = URL.create("postgresql+psycopg", username=values["POSTGRES_USER"],
                     password=values["POSTGRES_PASSWORD"], host="127.0.0.1",
                     port=int(values.get("POSTGRES_PORT") or "15432"), database="postgres",
                     query={"sslmode":"disable"})
    # Generated identifier uses hex only. No DATABASE_URL or development DB is reused.
    name = "twiggy_test_" + secrets.token_hex(8)
    admin = create_engine(url, isolation_level="AUTOCOMMIT", hide_parameters=True,
                          connect_args={"connect_timeout":5})
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
        target = create_engine(url.set(database=name), hide_parameters=True)
        try:
            subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True,
                           env={**os.environ,"DATABASE_URL":target.url.render_as_string(hide_password=False),
                                "DB_SSLMODE":"disable"})
            yield target
        finally:
            target.dispose()
            with admin.connect() as conn:
                conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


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



