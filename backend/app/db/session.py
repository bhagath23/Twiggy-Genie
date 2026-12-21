from collections.abc import Iterator
from functools import lru_cache
import os
from pathlib import Path

from dotenv import load_dotenv

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session


@lru_cache
def engine() -> Engine:
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    url = os.environ.get("DATABASE_URL") or URL.create(
        "postgresql+psycopg", username=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"], database=os.environ["POSTGRES_DB"],
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"), port=int(os.getenv("POSTGRES_PORT", "15432")),
    )
    return create_engine(url, hide_parameters=True, pool_pre_ping=True)


def db_session() -> Iterator[Session]:
    with Session(engine()) as session:
        yield session

