from datetime import date, datetime
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, UtcTimestamp, utc_now


def new_id() -> str:
    return uuid4().hex


class Identified:
    id: Mapped[str] = mapped_column(sa.String(32), primary_key=True, default=new_id)


class TenantOwned(Identified):
    shop_id: Mapped[str] = mapped_column(
        sa.ForeignKey("shops.id"), nullable=False, index=True
    )


class Shop(Identified, Base):
    __tablename__ = "shops"
    __table_args__ = (
        sa.CheckConstraint("currency = 'INR'", name="ck_shop_currency"),
        sa.CheckConstraint("catalog_revision >= 0", name="ck_shop_catalog_revision"),
    )

    name: Mapped[str] = mapped_column(sa.String(160))
    timezone: Mapped[str] = mapped_column(sa.String(64), default="Asia/Kolkata")
    currency: Mapped[str] = mapped_column(sa.String(3), default="INR")
    catalog_revision: Mapped[int] = mapped_column(default=0)
    event_position: Mapped[int] = mapped_column(sa.BigInteger, default=0, server_default="0")
    active: Mapped[bool] = mapped_column(default=True)
    gateway_credentials_ciphertext: Mapped[bytes | None] = mapped_column(sa.LargeBinary)
    webhook_endpoint_key: Mapped[str] = mapped_column(
        sa.String(32), unique=True, default=new_id
    )
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        UtcTimestamp(), default=utc_now, onupdate=utc_now
    )


class User(TenantOwned, Base):
    __tablename__ = "users"
    __table_args__ = (
        sa.UniqueConstraint("shop_id", "id", name="uq_user_shop_id"),
        sa.UniqueConstraint("shop_id", "email", name="uq_user_shop_email"),
        sa.UniqueConstraint("shop_id", "phone", name="uq_user_shop_phone"),
        sa.CheckConstraint(
            """(role = 'OWNER' AND (email IS NOT NULL OR phone IS NOT NULL)
                AND password_hash IS NOT NULL AND pin_hash IS NULL)
               OR (role IN ('CASHIER', 'KITCHEN') AND pin_hash IS NOT NULL
                AND password_hash IS NULL)""",
            name="ck_user_role_credentials",
        ),
    )

    role: Mapped[str] = mapped_column(sa.String(12))
    display_name: Mapped[str | None] = mapped_column(sa.String(160))
    email: Mapped[str | None] = mapped_column(sa.String(320))
    phone: Mapped[str | None] = mapped_column(sa.String(32))
    password_hash: Mapped[str | None] = mapped_column(sa.String(255))
    pin_hash: Mapped[str | None] = mapped_column(sa.String(255))
    enabled: Mapped[bool] = mapped_column(default=True)
    otp_enabled: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)


class DeviceSession(TenantOwned, Base):
    __tablename__ = "device_sessions"
    __table_args__ = (
        sa.UniqueConstraint("shop_id", "id", name="uq_session_shop_id"),
        sa.ForeignKeyConstraint(
            ["shop_id", "staff_user_id"], ["users.shop_id", "users.id"],
            name="fk_session_staff_shop",
        ),
        sa.CheckConstraint(
            "kind = 'STAFF' OR (kind = 'CUSTOMER' AND staff_user_id IS NULL)",
            name="ck_device_session_kind",
        ),
        sa.CheckConstraint("failed_attempts >= 0", name="ck_session_failed_attempts"),
    )

    kind: Mapped[str] = mapped_column(sa.String(12))
    staff_user_id: Mapped[str | None] = mapped_column(sa.String(32))
    credential_digest: Mapped[str] = mapped_column(sa.String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(UtcTimestamp())
    revoked_at: Mapped[datetime | None] = mapped_column(UtcTimestamp())
    failed_attempts: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(UtcTimestamp())


class MenuCategory(Base):
    __tablename__ = "menu_categories"
    __table_args__ = (sa.UniqueConstraint("shop_id", "name_key", name="uq_menu_category_name"),)

    shop_id: Mapped[str] = mapped_column(sa.ForeignKey("shops.id"), primary_key=True)
    id: Mapped[str] = mapped_column(sa.String(8), primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(64))
    name_key: Mapped[str] = mapped_column(sa.String(192))
    position: Mapped[int] = mapped_column()


class MenuItem(TenantOwned, Base):
    __tablename__ = "menu_items"
    __table_args__ = (
        sa.UniqueConstraint("shop_id", "id", name="uq_menu_item_shop_id"),
        sa.CheckConstraint(
            "unit_price_paise >= 0 AND parcel_price_paise >= 0",
            name="ck_menu_item_amounts",
        ),
        sa.CheckConstraint("catalog_revision >= 0", name="ck_menu_item_revision"),
    )

    labels: Mapped[dict[str, str]] = mapped_column(sa.JSON(none_as_null=True))
    category: Mapped[str] = mapped_column(sa.String(8), default="other", server_default="other")
    aliases: Mapped[list[str]] = mapped_column(
        sa.JSON(none_as_null=True), default=list, server_default="[]"
    )
    modifiers: Mapped[list[str]] = mapped_column(sa.JSON(none_as_null=True), default=list)
    unit_price_paise: Mapped[int] = mapped_column()
    parcel_price_paise: Mapped[int] = mapped_column(default=0)
    tax_category: Mapped[str] = mapped_column(sa.String(32), default="STANDARD")
    tax_bps: Mapped[int] = mapped_column(default=0, server_default="0")
    active: Mapped[bool] = mapped_column(default=True)
    in_stock: Mapped[bool] = mapped_column(default=True)
    catalog_revision: Mapped[int] = mapped_column(default=0)


class DailyTokenCounter(Base):
    __tablename__ = "daily_token_counters"
    __table_args__ = (
        sa.CheckConstraint("last_number >= 0", name="ck_daily_token_number"),
    )

    shop_id: Mapped[str] = mapped_column(sa.ForeignKey("shops.id"), primary_key=True)
    business_date: Mapped[date] = mapped_column(primary_key=True)
    last_number: Mapped[int] = mapped_column()


class Order(TenantOwned, Base):
    __tablename__ = "orders"
    __table_args__ = (
        sa.UniqueConstraint("shop_id", "id", name="uq_order_shop_id"),
        sa.UniqueConstraint("shop_id", "token_date", "token_number", name="uq_order_token"),
        sa.ForeignKeyConstraint(
            ["shop_id", "customer_session_id"],
            ["device_sessions.shop_id", "device_sessions.id"], name="fk_order_customer_shop",
        ),
        sa.CheckConstraint(
            "status IN ('DRAFT', 'AWAITING_PAYMENT', 'PAID', 'PREPARING', "
            "'READY', 'COMPLETED', 'VOIDED')",
            name="ck_order_status",
        ),
        sa.CheckConstraint(
            "payment_method IN ('UPI', 'CASH')", name="ck_order_payment_method"
        ),
        sa.CheckConstraint(
            "subtotal_paise >= 0 AND parcel_paise >= 0 AND tax_paise >= 0 "
            "AND total_paise = subtotal_paise + parcel_paise + tax_paise",
            name="ck_order_amounts",
        ),
        sa.CheckConstraint("currency = 'INR'", name="ck_order_currency"),
        sa.CheckConstraint("version > 0 AND quote_revision >= 0", name="ck_order_revision"),
        sa.CheckConstraint(
            """(token_date IS NULL AND token_number IS NULL AND paid_at IS NULL)
               OR (token_date IS NOT NULL AND token_number IS NOT NULL
                   AND token_number > 0 AND paid_at IS NOT NULL
                   AND payment_method IS NOT NULL)""",
            name="ck_order_token_fields",
        ),
        sa.CheckConstraint(
            "(status IN ('DRAFT', 'AWAITING_PAYMENT') AND token_number IS NULL) OR "
            "(status IN ('PAID', 'PREPARING', 'READY', 'COMPLETED') AND token_number IS NOT NULL) OR "
            "status = 'VOIDED'",
            name="ck_order_token_status",
        ),
    )

    customer_session_id: Mapped[str] = mapped_column(sa.String(32))
    status: Mapped[str] = mapped_column(sa.String(24), default="DRAFT")
    quote_revision: Mapped[int] = mapped_column(default=0)
    subtotal_paise: Mapped[int] = mapped_column(default=0)
    parcel_paise: Mapped[int] = mapped_column(default=0)
    tax_paise: Mapped[int] = mapped_column(default=0)
    total_paise: Mapped[int] = mapped_column(default=0)
    currency: Mapped[str] = mapped_column(sa.String(3), default="INR")
    sanity_flag: Mapped[bool] = mapped_column(default=False)
    payment_method: Mapped[str | None] = mapped_column(sa.String(8))
    paid_at: Mapped[datetime | None] = mapped_column(UtcTimestamp())
    token_date: Mapped[date | None] = mapped_column()
    token_number: Mapped[int | None] = mapped_column()
    version: Mapped[int] = mapped_column(default=1)
    void_reason: Mapped[str | None] = mapped_column(sa.String(160))
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)


class OrderItem(TenantOwned, Base):
    __tablename__ = "order_items"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["shop_id", "order_id"], ["orders.shop_id", "orders.id"],
            name="fk_order_item_order_shop",
        ),
        sa.ForeignKeyConstraint(
            ["shop_id", "menu_item_id"], ["menu_items.shop_id", "menu_items.id"],
            name="fk_order_item_menu_shop",
        ),
        sa.CheckConstraint("quantity > 0", name="ck_order_item_quantity"),
        sa.CheckConstraint(
            "unit_price_paise >= 0 AND line_total_paise >= 0",
            name="ck_order_item_amounts",
        ),
    )

    order_id: Mapped[str] = mapped_column(sa.String(32), index=True)
    menu_item_id: Mapped[str] = mapped_column(sa.String(32))
    item_label: Mapped[str] = mapped_column(sa.String(160))
    modifiers: Mapped[list[str]] = mapped_column(sa.JSON(none_as_null=True), default=list)
    quantity: Mapped[int] = mapped_column()
    takeaway: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    unit_price_paise: Mapped[int] = mapped_column()
    line_total_paise: Mapped[int] = mapped_column()
    parcel_paise: Mapped[int] = mapped_column(default=0, server_default="0")
    tax_paise: Mapped[int] = mapped_column(default=0, server_default="0")


class CheckoutAttempt(TenantOwned, Base):
    __tablename__ = "checkout_attempts"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["shop_id", "order_id"], ["orders.shop_id", "orders.id"],
            name="fk_checkout_order_shop",
        ),
        sa.UniqueConstraint(
            "shop_id", "provider", "provider_account_id", "qr_id", name="uq_checkout_qr"
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_checkout_expiry"),
        sa.CheckConstraint("amount_paise > 0 AND currency = 'INR'", name="ck_checkout_amount"),
    )

    order_id: Mapped[str] = mapped_column(sa.String(32), index=True)
    quote_revision: Mapped[int] = mapped_column()
    provider: Mapped[str] = mapped_column(sa.String(32))
    provider_account_id: Mapped[str] = mapped_column(sa.String(96))
    qr_id: Mapped[str] = mapped_column(sa.String(96))
    amount_paise: Mapped[int] = mapped_column()
    currency: Mapped[str] = mapped_column(sa.String(3), default="INR")
    created_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)
    expires_at: Mapped[datetime] = mapped_column(UtcTimestamp())
    display_url: Mapped[str | None] = mapped_column(sa.Text)
    last_polled_at: Mapped[datetime | None] = mapped_column(UtcTimestamp())
    provider_credited: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    close_requested: Mapped[bool] = mapped_column(default=False, server_default=sa.false())


class PaymentWebhookEvent(TenantOwned, Base):
    __tablename__ = "payment_webhook_events"
    __table_args__ = (
        sa.UniqueConstraint(
            "shop_id", "provider", "provider_account_id", "provider_event_id",
            name="uq_webhook_event_delivery",
        ),
    )

    provider: Mapped[str] = mapped_column(sa.String(32))
    provider_account_id: Mapped[str] = mapped_column(sa.String(96))
    provider_event_id: Mapped[str] = mapped_column(sa.String(128))
    event_type: Mapped[str] = mapped_column(sa.String(100))
    qr_id: Mapped[str | None] = mapped_column(sa.String(96))
    provider_payment_id: Mapped[str | None] = mapped_column(sa.String(96))
    body_digest: Mapped[str] = mapped_column(sa.String(64))
    received_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)
    processed_at: Mapped[datetime | None] = mapped_column(UtcTimestamp())
    outcome: Mapped[str | None] = mapped_column(sa.String(50))


class AuditLog(TenantOwned, Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["shop_id", "actor_user_id"], ["users.shop_id", "users.id"],
            name="fk_audit_actor_shop",
        ),
        sa.ForeignKeyConstraint(
            ["shop_id", "session_id"], ["device_sessions.shop_id", "device_sessions.id"],
            name="fk_audit_session_shop",
        ),
    )

    actor_user_id: Mapped[str | None] = mapped_column(sa.String(32))
    session_id: Mapped[str | None] = mapped_column(sa.String(32))
    action: Mapped[str] = mapped_column(sa.String(64))
    target_type: Mapped[str] = mapped_column(sa.String(64))
    target_id: Mapped[str | None] = mapped_column(sa.String(64))
    before: Mapped[dict | None] = mapped_column(sa.JSON(none_as_null=True))
    after: Mapped[dict | None] = mapped_column(sa.JSON(none_as_null=True))
    request_id: Mapped[str] = mapped_column(sa.String(96))
    occurred_at: Mapped[datetime] = mapped_column(UtcTimestamp(), default=utc_now)
