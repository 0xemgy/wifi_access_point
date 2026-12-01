"""Alembic environment. The connection is passed in by wap.db.database.Database.migrate().

For generating new revisions during development:
    alembic -c wap/migrations/alembic.ini revision --autogenerate -m "..."
"""

from alembic import context
from sqlalchemy import create_engine

from wap.db.models import Base

config = context.config
target_metadata = Base.metadata


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(config.get_main_option("sqlalchemy.url") or "sqlite:///var/wap.sqlite3")
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
