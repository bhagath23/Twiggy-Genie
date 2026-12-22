from alembic import context
from backend.app.db.session import engine
from backend.app.models import checkout, conversation
from backend.app.models.entities import Base

def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


if (connection := context.config.attributes.get("connection")) is not None:
    migrate(connection)
else:
    with engine().connect() as connection:
        migrate(connection)
