"""Store category lists per shop.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    categories = op.create_table(
        "menu_categories",
        sa.Column("shop_id", sa.String(32), sa.ForeignKey("shops.id"), primary_key=True),
        sa.Column("id", sa.String(8), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("name_key", sa.String(192), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.UniqueConstraint("shop_id", "name_key", name="uq_menu_category_name"),
    )
    items = sa.table("menu_items", sa.column("shop_id"), sa.column("category"))
    for position, (key, name) in enumerate((("tea", "Teas"), ("snack", "Snacks"))):
        op.execute(categories.insert().from_select(
            ["shop_id", "id", "name", "name_key", "position"],
            sa.select(items.c.shop_id, sa.literal(key), sa.literal(name), sa.literal(name.casefold()),
                      sa.literal(position)).where(items.c.category == key).distinct(),
        ))


def downgrade() -> None:
    items = sa.table("menu_items", sa.column("category"))
    op.execute(items.update().where(items.c.category.not_in(("tea", "snack", "other"))).values(category="other"))
    op.drop_table("menu_categories")
