"""Upgrade an existing database under a PostgreSQL session advisory lock."""
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from backend.app.db.session import engine

# Dedicated namespace for migration jobs. Owner locks use a different seed.
LOCK_SQL = "SELECT pg_try_advisory_lock(7480142021706)"


def main() -> None:
    with engine().connect() as connection:
        locked = connection.scalar(text(LOCK_SQL))
        connection.commit()
        if not locked:
            raise SystemExit("Another schema migration is running. Retry after it completes.")
        try:
            config = Config("alembic.ini")
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        finally:
            connection.rollback()
            connection.execute(text("SELECT pg_advisory_unlock(7480142021706)"))
            connection.commit()


if __name__ == "__main__":
    main()
