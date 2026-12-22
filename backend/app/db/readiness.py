from functools import lru_cache

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session


@lru_cache(maxsize=1)
def expected_heads() -> set[str]:
    return set(ScriptDirectory.from_config(Config("alembic.ini")).get_heads())


def schema_ready(db: Session) -> bool:
    try:
        return set(MigrationContext.configure(db.connection()).get_current_heads()) == expected_heads()
    except SQLAlchemyError:
        return False
