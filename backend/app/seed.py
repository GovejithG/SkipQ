from uuid import NAMESPACE_URL, uuid5

from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import Connection

from app.config import Settings
from app.db import make_engine
from app.models import MenuCategory, MenuItem, Shop
from app.modules.menu_catalog.starter import starter_categories, starter_items

DEMO_SHOP_ID = uuid5(NAMESPACE_URL, "skipq:demo:tea-counter").hex


def seed_demo(connection: Connection) -> None:
    if connection.dialect.name != "sqlite" or not connection.in_transaction():
        raise ValueError("seed requires a local SQLite transaction")

    shops = Shop.__table__
    shop = insert(shops).values(id=DEMO_SHOP_ID, name="SkipQ Demo Tea Counter")
    connection.execute(shop.on_conflict_do_nothing(index_elements=[shops.c.id]))

    categories = MenuCategory.__table__
    connection.execute(insert(categories).values(list(starter_categories(DEMO_SHOP_ID))).on_conflict_do_nothing())
    existing = dict(connection.execute(
        categories.select().with_only_columns(categories.c.name_key, categories.c.id)
        .where(categories.c.shop_id == DEMO_SHOP_ID)
    ).all())
    starter_ids = {row["id"]: existing[row["name_key"]] for row in starter_categories(DEMO_SHOP_ID)}

    menu = MenuItem.__table__
    rows = [
        {**item, "id": uuid5(NAMESPACE_URL, f"skipq:demo:tea-counter:{slug}").hex,
         "category": starter_ids[item["category"]]}
        for slug, item in starter_items(DEMO_SHOP_ID)
    ]
    items = insert(menu).values(rows)
    connection.execute(items.on_conflict_do_nothing(index_elements=[menu.c.id]))


def main() -> None:
    settings = Settings()
    if settings.voice_provider != "mock" or settings.payment_provider != "mock":
        raise SystemExit("Demo seed requires both providers to be configured as mock.")

    engine = make_engine(settings.database_url)
    try:
        with engine.begin() as connection:
            seed_demo(connection)
    finally:
        engine.dispose()
    print(f"Demo catalog available for shop {DEMO_SHOP_ID}.")


if __name__ == "__main__":
    main()
