"""Persist authentication sessions, OTP challenges, and rate limits."""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "auth_rate_limits",
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("ip_digest", sa.String(64), nullable=False),
        sa.Column("window", sa.BigInteger(), nullable=False),
        sa.Column("hits", sa.Integer(), nullable=False),
        sa.CheckConstraint("hits > 0", name="ck_auth_rate_limit_hits"),
        sa.PrimaryKeyConstraint("action", "ip_digest"),
    )
    op.create_table(
        "owner_otp_challenges",
        sa.Column("user_id", sa.String(32), nullable=False),
        sa.Column("code_digest", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("shop_id", sa.String(32), nullable=False),
        sa.Column("id", sa.String(32), nullable=False),
        sa.CheckConstraint("attempts >= 0 AND attempts <= 5", name="ck_otp_attempts"),
        sa.ForeignKeyConstraint(
            ["shop_id", "user_id"], ["users.shop_id", "users.id"], name="fk_otp_user_shop"
        ),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_owner_otp_challenges_shop_id", "owner_otp_challenges", ["shop_id"])
    op.create_index("ix_owner_otp_challenges_user_id", "owner_otp_challenges", ["user_id"])
    op.create_table(
        "login_sessions",
        sa.Column("user_id", sa.String(32), nullable=False),
        sa.Column("device_id", sa.String(32), nullable=True),
        sa.Column("refresh_generation", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("shop_id", sa.String(32), nullable=False),
        sa.Column("id", sa.String(32), nullable=False),
        sa.CheckConstraint("refresh_generation >= 0", name="ck_login_generation"),
        sa.ForeignKeyConstraint(
            ["shop_id", "device_id"], ["device_sessions.shop_id", "device_sessions.id"],
            name="fk_login_session_device_shop",
        ),
        sa.ForeignKeyConstraint(
            ["shop_id", "user_id"], ["users.shop_id", "users.id"],
            name="fk_login_session_user_shop",
        ),
        sa.ForeignKeyConstraint(["shop_id"], ["shops.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_login_sessions_device_id", "login_sessions", ["device_id"])
    op.create_index("ix_login_sessions_shop_id", "login_sessions", ["shop_id"])
    op.create_index("ix_login_sessions_user_id", "login_sessions", ["user_id"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            CREATE FUNCTION skipq_prevent_audit_mutation() RETURNS trigger AS $audit$
            BEGIN
                RAISE EXCEPTION 'audit log is append-only';
            END;
            $audit$ LANGUAGE plpgsql
        """)
        op.execute("""
            CREATE TRIGGER audit_logs_append_only BEFORE UPDATE OR DELETE OR TRUNCATE
            ON audit_logs FOR EACH STATEMENT EXECUTE FUNCTION skipq_prevent_audit_mutation()
        """)
    else:
        for operation in ("UPDATE", "DELETE"):
            op.execute(f"""
                CREATE TRIGGER audit_logs_no_{operation.lower()} BEFORE {operation} ON audit_logs
                BEGIN
                    SELECT RAISE(ABORT, 'audit log is append-only');
                END
            """)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER audit_logs_append_only ON audit_logs")
        op.execute("DROP FUNCTION skipq_prevent_audit_mutation()")
    else:
        op.execute("DROP TRIGGER audit_logs_no_update")
        op.execute("DROP TRIGGER audit_logs_no_delete")

    op.drop_table("login_sessions")
    op.drop_table("owner_otp_challenges")
    op.drop_table("auth_rate_limits")
