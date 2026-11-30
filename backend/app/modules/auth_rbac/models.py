from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UtcTimestamp, utc_now
from app.models import TenantOwned


class LoginSession(TenantOwned, Base):
    __tablename__ = "login_sessions"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["shop_id", "user_id"], ["users.shop_id", "users.id"],
            name="fk_login_session_user_shop",
        ),
        sa.ForeignKeyConstraint(
            ["shop_id", "device_id"], ["device_sessions.shop_id", "device_sessions.id"],
            name="fk_login_session_device_shop",
        ),
        sa.CheckConstraint("refresh_generation >= 0", name="ck_login_generation"),
    )

    user_id: Mapped[str] = mapped_column(sa.String(32), index=True)
    device_id: Mapped[str | None] = mapped_column(sa.String(32), index=True)
    refresh_generation: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(UtcTimestamp())
    revoked_at: Mapped[datetime | None] = mapped_column(UtcTimestamp())


class OwnerOtp(TenantOwned, Base):
    __tablename__ = "owner_otp_challenges"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["shop_id", "user_id"], ["users.shop_id", "users.id"], name="fk_otp_user_shop"
        ),
        sa.CheckConstraint("attempts >= 0 AND attempts <= 5", name="ck_otp_attempts"),
    )

    user_id: Mapped[str] = mapped_column(sa.String(32), index=True)
    code_digest: Mapped[str] = mapped_column(sa.String(64))
    expires_at: Mapped[datetime] = mapped_column(UtcTimestamp())
    attempts: Mapped[int] = mapped_column(default=0)
    consumed_at: Mapped[datetime | None] = mapped_column(UtcTimestamp())


class AuthRateLimit(Base):
    __tablename__ = "auth_rate_limits"
    __table_args__ = (sa.CheckConstraint("hits > 0", name="ck_auth_rate_limit_hits"),)

    action: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    ip_digest: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    window: Mapped[int] = mapped_column(sa.BigInteger)
    hits: Mapped[int] = mapped_column()


class RegisteredOwnerContact(Base):
    __tablename__ = "registered_owner_contacts"

    contact: Mapped[str] = mapped_column(sa.String(320), primary_key=True)
