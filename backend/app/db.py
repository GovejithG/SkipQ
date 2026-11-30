from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, create_engine, event
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from app.config import BACKEND_DIR


class Base(DeclarativeBase):
    pass


class UtcTimestamp(TypeDecorator):
    """Round-trip aware UTC instants on both SQLite and PostgreSQL."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("timestamps must include a timezone")
        return value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.utcoffset() is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


def utc_now() -> datetime:
    return datetime.now(UTC)


def database_url(value: str) -> URL:
    url = make_url(value)
    if url.drivername in {"postgres", "postgresql"}:
        return url.set(drivername="postgresql+psycopg")

    if url.get_backend_name() == "sqlite" and url.database not in {None, ":memory:"}:
        path = Path(url.database)
        if not path.is_absolute() and not url.query.get("uri"):
            return url.set(database=(BACKEND_DIR / path).resolve().as_posix())
    return url


def make_engine(url: str | URL) -> Engine:
    url = database_url(url) if isinstance(url, str) else url
    if url.get_backend_name() != "sqlite":
        return create_engine(url)

    engine = create_engine(url, connect_args={"timeout": 15})

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            # Apply audit DELETE triggers when SQLite replaces an existing row.
            cursor.execute("PRAGMA recursive_triggers=ON")
        finally:
            cursor.close()

    return engine
