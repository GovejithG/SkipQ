"""Add menu categories and backfill the starter items.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("menu_items", sa.Column("category", sa.String(8), nullable=False, server_default="other"))
    items = sa.table("menu_items", sa.column("labels", sa.JSON), sa.column("category", sa.String(8)))
    category_names = {
        "tea": ("Sulaimani", "Ginger Tea", "Cutting Chai"),
        "snack": ("Egg Puff", "Samosa", "Pazham Pori"),
    }
    for category, names in category_names.items():
        op.execute(items.update().where(items.c.labels["en-IN"].as_string().in_(names)).values(category=category))


def downgrade() -> None:
    op.drop_column("menu_items", "category")
