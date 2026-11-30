"""store owner display names and reserve self-serve registration contacts

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("display_name", sa.String(160), nullable=True))
    op.create_table(
        "registered_owner_contacts",
        sa.Column("contact", sa.String(320), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("registered_owner_contacts")
    op.drop_column("users", "display_name")
