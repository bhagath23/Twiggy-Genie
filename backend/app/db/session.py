from collections.abc import Iterator
from functools import lru_cache
import os
from pathlib import Path

from dotenv import load_dotenv

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session


def direct_neon_url(url: URL) -> URL:
    """Use Neon direct sessions for startup options and advisory locks."""
    endpoint, dot, domain = (url.host or "").partition(".")
    if endpoint.endswith("-pooler") and domain.lower().endswith(".neon.tech"):
        return url.set(host=endpoint.removesuffix("-pooler") + dot + domain)
    return url


@lru_cache
def engine() -> Engine:
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    url = os.environ.get("DATABASE_URL") or URL.create(
        "postgresql+psycopg", username=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"], database=os.environ["POSTGRES_DB"],
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"), port=int(os.getenv("POSTGRES_PORT", "15432")),
    )
    url = direct_neon_url(make_url(url))
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    if url.drivername != "postgresql+psycopg":
        raise ValueError("DATABASE_URL must use PostgreSQL with psycopg")
    args = {"connect_timeout":5, "options":"-c statement_timeout=15000 -c lock_timeout=5000"}
    if os.getenv("DB_SSLMODE"):
        # The advisory-lock connection also uses this URL.
        url = url.update_query_dict({"sslmode":os.environ["DB_SSLMODE"]})
    return create_engine(
        url, hide_parameters=True, pool_pre_ping=True,
        pool_size=int(os.getenv("DB_POOL_SIZE", "8")),
        max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "8")),
        pool_timeout=float(os.getenv("DB_POOL_TIMEOUT", "3")),
        connect_args=args,
    )


def db_session() -> Iterator[Session]:
    with Session(engine()) as session:
        yield session
