from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection

from app.models import DailyTokenCounter

IST = ZoneInfo("Asia/Kolkata")


def token_business_date(instant: datetime) -> date:
    if instant.utcoffset() is None:
        raise ValueError("token allocation requires a timezone-aware instant")
    return instant.astimezone(IST).date()


def next_daily_token(
    connection: Connection, shop_id: str, allocation_instant: datetime
) -> tuple[date, int]:
    """Reserve a number inside the caller's verified paid-order transaction."""
    if not connection.in_transaction():
        raise RuntimeError("token allocation requires an open transaction")

    day = token_business_date(allocation_instant)
    counter = DailyTokenCounter.__table__
    if connection.dialect.name == "sqlite":
        insert = sqlite_insert
    elif connection.dialect.name == "postgresql":
        insert = pg_insert
    else:
        raise ValueError("token allocation supports SQLite and PostgreSQL")

    statement = insert(counter).values(shop_id=shop_id, business_date=day, last_number=1)
    statement = statement.on_conflict_do_update(
        index_elements=[counter.c.shop_id, counter.c.business_date],
        set_={"last_number": counter.c.last_number + 1},
    ).returning(counter.c.last_number)
    return day, connection.execute(statement).scalar_one()
