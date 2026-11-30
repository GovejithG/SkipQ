from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UtcTimestamp, utc_now
from app.models import TenantOwned


class CommerceOperation(Base):
    __tablename__ = "commerce_operations"

    shop_id: Mapped[str] = mapped_column(sa.ForeignKey("shops.id"), primary_key=True)
    action: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    actor: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    key: Mapped[str] = mapped_column(sa.String(128), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(sa.String(64))
    response: Mapped[dict | None] = mapped_column(sa.JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)


class CommerceEvent(Base):
    __tablename__ = "commerce_events"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["shop_id", "order_id"], ["orders.shop_id", "orders.id"], name="fk_commerce_event_order"
        ),
    )

    shop_id: Mapped[str] = mapped_column(sa.ForeignKey("shops.id"), primary_key=True)
    position: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True)
    order_id: Mapped[str | None] = mapped_column(sa.String(32))
    event_type: Mapped[str] = mapped_column(sa.String(40))
    data: Mapped[dict] = mapped_column(sa.JSON)
    occurred_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)


class PaymentRecord(TenantOwned, Base):
    __tablename__ = "payment_records"
    __table_args__ = (
        sa.UniqueConstraint("shop_id", "id", name="uq_payment_record_shop"),
        sa.UniqueConstraint(
            "provider", "provider_account_id", "payment_id", name="uq_provider_payment"
        ),
        sa.UniqueConstraint("shop_id", "settled_order_id", name="uq_paid_order"),
        sa.CheckConstraint("amount_paise > 0", name="ck_payment_record_amount"),
        sa.CheckConstraint(
            "settled_order_id IS NULL OR settled_order_id = order_id",
            name="ck_payment_record_settlement",
        ),
        sa.ForeignKeyConstraint(
            ["shop_id", "order_id"], ["orders.shop_id", "orders.id"], name="fk_payment_record_order"
        ),
    )

    order_id: Mapped[str] = mapped_column(sa.String(32), index=True)
    settled_order_id: Mapped[str | None] = mapped_column(sa.String(32))
    provider: Mapped[str] = mapped_column(sa.String(32))
    provider_account_id: Mapped[str] = mapped_column(sa.String(96))
    payment_id: Mapped[str] = mapped_column(sa.String(96))
    amount_paise: Mapped[int] = mapped_column()
    currency: Mapped[str] = mapped_column(sa.String(3))
    outcome: Mapped[str] = mapped_column(sa.String(32))
    occurred_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)


class RefundJob(TenantOwned, Base):
    __tablename__ = "refund_jobs"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["shop_id", "payment_record_id"], ["payment_records.shop_id", "payment_records.id"],
            name="fk_refund_job_payment",
        ),
        sa.UniqueConstraint("shop_id", "payment_record_id", name="uq_refund_job_payment"),
    )

    payment_record_id: Mapped[str] = mapped_column(sa.String(32))
    status: Mapped[str] = mapped_column(sa.String(20), default="PENDING", index=True)
    provider_refund_id: Mapped[str | None] = mapped_column(sa.String(96))
    reason: Mapped[str] = mapped_column(sa.String(40))
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)
