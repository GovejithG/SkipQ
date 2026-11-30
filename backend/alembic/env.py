from alembic import context

from app.config import Settings
from app.db import Base, UtcTimestamp, database_url, make_engine
import app.models  # noqa: F401 - register the migration metadata.
import app.modules.auth_rbac.models  # noqa: F401 - register authentication tables.
import app.modules.order_pricing_engine.models  # noqa: F401 - register commerce tables.
import app.modules.voice_pipeline.models  # noqa: F401 - register voice tables.

url = database_url(Settings().database_url)


def render_item(kind, value, _autogen_context):
    if kind == "type" and isinstance(value, UtcTimestamp):
        return "sa.DateTime(timezone=True)"
    return False


def run_offline():
    context.configure(
        url=url,
        target_metadata=Base.metadata,
        literal_binds=True,
        render_item=render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_online():
    engine = make_engine(url)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=Base.metadata,
                render_item=render_item,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
