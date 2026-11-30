from datetime import date, datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UtcTimestamp, utc_now
from app.models import TenantOwned


class VoiceDailyUsage(Base):
    __tablename__ = "voice_daily_usage"
    __table_args__ = (sa.CheckConstraint("requests > 0", name="ck_voice_request_count"),)

    shop_id: Mapped[str] = mapped_column(sa.ForeignKey("shops.id"), primary_key=True)
    business_date: Mapped[date] = mapped_column(primary_key=True)
    requests: Mapped[int] = mapped_column()


class VoiceAttempt(TenantOwned, Base):
    __tablename__ = "voice_attempts"
    __table_args__ = (
        sa.UniqueConstraint("shop_id", "session_id", "request_key", name="uq_voice_session_request"),
        sa.ForeignKeyConstraint(
            ["shop_id", "session_id"], ["device_sessions.shop_id", "device_sessions.id"],
            name="fk_voice_session_shop",
        ),
        sa.ForeignKeyConstraint(
            ["shop_id", "order_id"], ["orders.shop_id", "orders.id"], name="fk_voice_order_shop",
        ),
    )

    session_id: Mapped[str] = mapped_column(sa.String(32))
    request_key: Mapped[str] = mapped_column(sa.String(128))
    order_id: Mapped[str | None] = mapped_column(sa.String(32), index=True)
    state: Mapped[str] = mapped_column(sa.String(16), default="RUNNING")
    result: Mapped[dict | None] = mapped_column(sa.JSON(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(sa.String(40))
    asr_ms: Mapped[int | None] = mapped_column()
    llm_ms: Mapped[int | None] = mapped_column()
    tts_ms: Mapped[int | None] = mapped_column()
    tts_claimed: Mapped[bool] = mapped_column(default=False)
    was_manually_edited: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)


class VoiceOrderTelemetry(Base):
    __tablename__ = "voice_order_telemetry"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["shop_id", "order_id"], ["orders.shop_id", "orders.id"], name="fk_voice_log_order_shop",
        ),
    )

    shop_id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    order_id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    metrics: Mapped[dict] = mapped_column(sa.JSON)
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)
