from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from app.db import make_engine
from app.models import DeviceSession, MenuCategory, MenuItem, Order, OrderItem, Shop, User
from app.modules.ledger_reconciliation.tokens import next_daily_token
from app.seed import DEMO_SHOP_ID, main as seed_command, seed_demo

BACKEND_DIR = Path(__file__).resolve().parents[1]
BEFORE_MIDNIGHT = datetime(2026, 11, 29, 18, 29, 59, tzinfo=UTC)
MIDNIGHT = datetime(2026, 11, 29, 18, 30, tzinfo=UTC)
OTHER_SHOP = "other-shop"


@pytest.fixture
def migrated_db(tmp_path, monkeypatch):
    url = sa.URL.create("sqlite", database=str(tmp_path / "test.db"))
    monkeypatch.setenv("DATABASE_URL", url.render_as_string(hide_password=False))
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    command.upgrade(config, "head")
    engine = make_engine(url)
    try:
        yield engine, config
    finally:
        engine.dispose()


def test_migration_matches_models_and_round_trips(migrated_db):
    engine, config = migrated_db
    command.check(config)
    assert "orders" in sa.inspect(engine).get_table_names()
    command.downgrade(config, "base")
    assert "orders" not in sa.inspect(engine).get_table_names()
    command.upgrade(config, "head")
    assert "orders" in sa.inspect(engine).get_table_names()


def test_seed_preserves_existing_catalog_and_has_distinct_alias_lists(migrated_db):
    engine, _ = migrated_db
    items = MenuItem.__table__
    with engine.begin() as connection:
        seed_demo(connection)
        initial = connection.execute(sa.select(items).order_by(items.c.id)).mappings().all()
        ginger, = [row for row in initial if row.labels["en-IN"] == "Ginger Tea"]
        assert ginger.aliases == ["adrak chai", "inji chaya", "shunti tea"]
        assert sorted(row.category for row in initial) == ["snack"] * 3 + ["tea"] * 3
        assert all(row.aliases == [] for row in initial if row.id != ginger.id)
        connection.execute(
            items.update().where(items.c.id == ginger.id).values(unit_price_paise=2300)
        )
        seed_demo(connection)
        after = connection.execute(sa.select(items).order_by(items.c.id)).mappings().all()
        assert len(after) == len(initial) == 6
        assert [row.id for row in after] == [row.id for row in initial]
        assert next(row for row in after if row.id == ginger.id).unit_price_paise == 2300


def test_menu_category_migration_preserves_existing_catalog(migrated_db):
    engine, config = migrated_db
    items = MenuItem.__table__
    with engine.begin() as connection:
        seed_demo(connection)
        connection.execute(items.insert().values(
            id="custom-item", shop_id=DEMO_SHOP_ID, labels={"en-IN": "House Special"},
            unit_price_paise=3500,
        ))
    command.downgrade(config, "0005")
    command.upgrade(config, "head")
    with engine.connect() as connection:
        rows = {row.labels["en-IN"]: row for row in connection.execute(sa.select(items))}
        assert rows["Ginger Tea"].category == "tea"
        assert rows["Samosa"].category == "snack"
        assert rows["House Special"].category == "other"
        assert rows["House Special"].unit_price_paise == 3500
        assert connection.execute(sa.select(MenuCategory.id, MenuCategory.name).where(
            MenuCategory.shop_id == DEMO_SHOP_ID,
        ).order_by(MenuCategory.position)).all() == [("tea", "Teas"), ("snack", "Snacks")]


@pytest.mark.parametrize("already_has_shop", [False, True])
def test_startup_seed_only_creates_a_demo_in_an_empty_database(migrated_db, monkeypatch, already_has_shop):
    engine, _ = migrated_db
    monkeypatch.setenv("VOICE_PROVIDER", "sarvam")
    monkeypatch.setenv("PAYMENT_PROVIDER", "mock")
    if already_has_shop:
        with engine.begin() as connection:
            connection.execute(Shop.__table__.insert().values(id=OTHER_SHOP, name="Registered shop"))

    seed_command(["--if-empty"])
    seed_command(["--if-empty"])

    with engine.connect() as connection:
        assert connection.scalars(sa.select(Shop.id)).all() == [OTHER_SHOP if already_has_shop else DEMO_SHOP_ID]
        assert connection.scalar(sa.select(sa.func.count()).select_from(MenuItem)) == (0 if already_has_shop else 6)
        assert connection.scalar(sa.select(sa.func.count()).select_from(User)) == 0


def test_token_allocation_rolls_back_and_is_atomic_across_connections(migrated_db):
    engine, _ = migrated_db
    with engine.begin() as connection:
        connection.execute(Shop.__table__.insert(), [
            {"id": DEMO_SHOP_ID, "name": "First shop"},
            {"id": OTHER_SHOP, "name": "Other shop"},
        ])

    with engine.connect() as connection:
        tx = connection.begin()
        assert next_daily_token(connection, DEMO_SHOP_ID, BEFORE_MIDNIGHT) == (
            date(2026, 11, 29), 1
        )
        tx.rollback()

    def allocate(_):
        with engine.begin() as connection:
            return next_daily_token(connection, DEMO_SHOP_ID, BEFORE_MIDNIGHT)

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sorted(pool.map(allocate, range(24))) == [
            (date(2026, 11, 29), number) for number in range(1, 25)
        ]

    with engine.begin() as connection:
        assert next_daily_token(connection, DEMO_SHOP_ID, MIDNIGHT) == (
            date(2026, 11, 30), 1
        )
        assert next_daily_token(connection, OTHER_SHOP, BEFORE_MIDNIGHT) == (
            date(2026, 11, 29), 1
        )


def test_utc_round_trip_and_cross_shop_order_item_is_rejected(migrated_db):
    engine, _ = migrated_db
    orders = Order.__table__
    items = MenuItem.__table__
    sessions = DeviceSession.__table__
    with engine.begin() as connection:
        seed_demo(connection)
        connection.execute(Shop.__table__.insert().values(id=OTHER_SHOP, name="Other"))
        connection.execute(
            sessions.insert().values(
                id="customer-session", shop_id=OTHER_SHOP, kind="CUSTOMER",
                credential_digest="test-digest", expires_at=MIDNIGHT + timedelta(days=1),
            )
        )
        offset_time = MIDNIGHT.astimezone(timezone(timedelta(hours=5, minutes=30)))
        connection.execute(
            orders.insert().values(
                id="draft", shop_id=OTHER_SHOP,
                customer_session_id="customer-session", created_at=offset_time,
            )
        )
        stored = connection.scalar(sa.select(orders.c.created_at))
        assert stored == MIDNIGHT
        assert stored.tzinfo == UTC
        foreign_item_id = connection.scalar(
            sa.select(items.c.id).where(items.c.shop_id == DEMO_SHOP_ID).limit(1)
        )

        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(
                OrderItem.__table__.insert().values(
                    shop_id=OTHER_SHOP, order_id="draft", menu_item_id=foreign_item_id,
                    item_label="Foreign item", quantity=1,
                    unit_price_paise=2000, line_total_paise=2000,
                )
            )

        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.execute(
                orders.insert().values(
                    shop_id=DEMO_SHOP_ID, customer_session_id="customer-session",
                )
            )
