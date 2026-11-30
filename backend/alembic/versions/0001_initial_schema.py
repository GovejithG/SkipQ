"""initial schema

Revision ID: 0001
"""

from alembic import op
import sqlalchemy as sa


revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'shops',
    sa.Column('name', sa.String(length=160), nullable=False),
    sa.Column('timezone', sa.String(length=64), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('catalog_revision', sa.Integer(), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('gateway_credentials_ciphertext', sa.LargeBinary(), nullable=True),
    sa.Column('webhook_endpoint_key', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.CheckConstraint("currency = 'INR'", name='ck_shop_currency'),
    sa.CheckConstraint('catalog_revision >= 0', name='ck_shop_catalog_revision'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('webhook_endpoint_key'),
    )
    op.create_table(
        'daily_token_counters',
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('business_date', sa.Date(), nullable=False),
    sa.Column('last_number', sa.Integer(), nullable=False),
    sa.CheckConstraint('last_number >= 0', name='ck_daily_token_number'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('shop_id', 'business_date'),
    )
    op.create_table(
        'menu_items',
    sa.Column('labels', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('aliases', sa.JSON(none_as_null=True), server_default='[]', nullable=False),
    sa.Column('modifiers', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('unit_price_paise', sa.Integer(), nullable=False),
    sa.Column('parcel_price_paise', sa.Integer(), nullable=False),
    sa.Column('tax_category', sa.String(length=32), nullable=False),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('in_stock', sa.Boolean(), nullable=False),
    sa.Column('catalog_revision', sa.Integer(), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.CheckConstraint('catalog_revision >= 0', name='ck_menu_item_revision'),
    sa.CheckConstraint('unit_price_paise >= 0 AND parcel_price_paise >= 0', name='ck_menu_item_amounts'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('shop_id', 'id', name='uq_menu_item_shop_id'),
    )
    op.create_index(op.f('ix_menu_items_shop_id'), 'menu_items', ['shop_id'], unique=False)
    op.create_table(
        'payment_webhook_events',
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('provider_account_id', sa.String(length=96), nullable=False),
    sa.Column('provider_event_id', sa.String(length=128), nullable=False),
    sa.Column('event_type', sa.String(length=100), nullable=False),
    sa.Column('qr_id', sa.String(length=96), nullable=True),
    sa.Column('provider_payment_id', sa.String(length=96), nullable=True),
    sa.Column('body_digest', sa.String(length=64), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('outcome', sa.String(length=50), nullable=True),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('shop_id', 'provider', 'provider_account_id', 'provider_event_id', name='uq_webhook_event_delivery'),
    )
    op.create_index(op.f('ix_payment_webhook_events_shop_id'), 'payment_webhook_events', ['shop_id'], unique=False)
    op.create_table(
        'users',
    sa.Column('role', sa.String(length=12), nullable=False),
    sa.Column('email', sa.String(length=320), nullable=True),
    sa.Column('phone', sa.String(length=32), nullable=True),
    sa.Column('password_hash', sa.String(length=255), nullable=True),
    sa.Column('pin_hash', sa.String(length=255), nullable=True),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('otp_enabled', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.CheckConstraint("(role = 'OWNER' AND (email IS NOT NULL OR phone IS NOT NULL)\n                AND password_hash IS NOT NULL AND pin_hash IS NULL)\n               OR (role IN ('CASHIER', 'KITCHEN') AND pin_hash IS NOT NULL\n                AND password_hash IS NULL)", name='ck_user_role_credentials'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('shop_id', 'email', name='uq_user_shop_email'),
    sa.UniqueConstraint('shop_id', 'id', name='uq_user_shop_id'),
    sa.UniqueConstraint('shop_id', 'phone', name='uq_user_shop_phone'),
    )
    op.create_index(op.f('ix_users_shop_id'), 'users', ['shop_id'], unique=False)
    op.create_table(
        'device_sessions',
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('staff_user_id', sa.String(length=32), nullable=True),
    sa.Column('credential_digest', sa.String(length=128), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('failed_attempts', sa.Integer(), nullable=False),
    sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.CheckConstraint("kind = 'STAFF' OR (kind = 'CUSTOMER' AND staff_user_id IS NULL)", name='ck_device_session_kind'),
    sa.CheckConstraint('failed_attempts >= 0', name='ck_session_failed_attempts'),
    sa.ForeignKeyConstraint(['shop_id', 'staff_user_id'], ['users.shop_id', 'users.id'], name='fk_session_staff_shop'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('credential_digest'),
    sa.UniqueConstraint('shop_id', 'id', name='uq_session_shop_id'),
    )
    op.create_index(op.f('ix_device_sessions_shop_id'), 'device_sessions', ['shop_id'], unique=False)
    op.create_table(
        'audit_logs',
    sa.Column('actor_user_id', sa.String(length=32), nullable=True),
    sa.Column('session_id', sa.String(length=32), nullable=True),
    sa.Column('action', sa.String(length=64), nullable=False),
    sa.Column('target_type', sa.String(length=64), nullable=False),
    sa.Column('target_id', sa.String(length=64), nullable=True),
    sa.Column('before', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('after', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('request_id', sa.String(length=96), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.ForeignKeyConstraint(['shop_id', 'actor_user_id'], ['users.shop_id', 'users.id'], name='fk_audit_actor_shop'),
    sa.ForeignKeyConstraint(['shop_id', 'session_id'], ['device_sessions.shop_id', 'device_sessions.id'], name='fk_audit_session_shop'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_audit_logs_shop_id'), 'audit_logs', ['shop_id'], unique=False)
    op.create_table(
        'orders',
    sa.Column('customer_session_id', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('quote_revision', sa.Integer(), nullable=False),
    sa.Column('subtotal_paise', sa.Integer(), nullable=False),
    sa.Column('parcel_paise', sa.Integer(), nullable=False),
    sa.Column('tax_paise', sa.Integer(), nullable=False),
    sa.Column('total_paise', sa.Integer(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('sanity_flag', sa.Boolean(), nullable=False),
    sa.Column('payment_method', sa.String(length=8), nullable=True),
    sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('token_date', sa.Date(), nullable=True),
    sa.Column('token_number', sa.Integer(), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('void_reason', sa.String(length=160), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.CheckConstraint("(status IN ('DRAFT', 'AWAITING_PAYMENT') AND token_number IS NULL) OR (status IN ('PAID', 'PREPARING', 'READY', 'COMPLETED') AND token_number IS NOT NULL) OR status = 'VOIDED'", name='ck_order_token_status'),
    sa.CheckConstraint("currency = 'INR'", name='ck_order_currency'),
    sa.CheckConstraint("payment_method IN ('UPI', 'CASH')", name='ck_order_payment_method'),
    sa.CheckConstraint("status IN ('DRAFT', 'AWAITING_PAYMENT', 'PAID', 'PREPARING', 'READY', 'COMPLETED', 'VOIDED')", name='ck_order_status'),
    sa.CheckConstraint('(token_date IS NULL AND token_number IS NULL AND paid_at IS NULL)\n               OR (token_date IS NOT NULL AND token_number IS NOT NULL\n                   AND token_number > 0 AND paid_at IS NOT NULL\n                   AND payment_method IS NOT NULL)', name='ck_order_token_fields'),
    sa.CheckConstraint('subtotal_paise >= 0 AND parcel_paise >= 0 AND tax_paise >= 0 AND total_paise = subtotal_paise + parcel_paise + tax_paise', name='ck_order_amounts'),
    sa.CheckConstraint('version > 0 AND quote_revision >= 0', name='ck_order_revision'),
    sa.ForeignKeyConstraint(['shop_id', 'customer_session_id'], ['device_sessions.shop_id', 'device_sessions.id'], name='fk_order_customer_shop'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('shop_id', 'id', name='uq_order_shop_id'),
    sa.UniqueConstraint('shop_id', 'token_date', 'token_number', name='uq_order_token'),
    )
    op.create_index(op.f('ix_orders_shop_id'), 'orders', ['shop_id'], unique=False)
    op.create_table(
        'checkout_attempts',
    sa.Column('order_id', sa.String(length=32), nullable=False),
    sa.Column('quote_revision', sa.Integer(), nullable=False),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('provider_account_id', sa.String(length=96), nullable=False),
    sa.Column('qr_id', sa.String(length=96), nullable=False),
    sa.Column('amount_paise', sa.Integer(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.CheckConstraint("amount_paise > 0 AND currency = 'INR'", name='ck_checkout_amount'),
    sa.CheckConstraint('expires_at > created_at', name='ck_checkout_expiry'),
    sa.ForeignKeyConstraint(['shop_id', 'order_id'], ['orders.shop_id', 'orders.id'], name='fk_checkout_order_shop'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('shop_id', 'provider', 'provider_account_id', 'qr_id', name='uq_checkout_qr'),
    )
    op.create_index(op.f('ix_checkout_attempts_order_id'), 'checkout_attempts', ['order_id'], unique=False)
    op.create_index(op.f('ix_checkout_attempts_shop_id'), 'checkout_attempts', ['shop_id'], unique=False)
    op.create_table(
        'order_items',
    sa.Column('order_id', sa.String(length=32), nullable=False),
    sa.Column('menu_item_id', sa.String(length=32), nullable=False),
    sa.Column('item_label', sa.String(length=160), nullable=False),
    sa.Column('modifiers', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('unit_price_paise', sa.Integer(), nullable=False),
    sa.Column('line_total_paise', sa.Integer(), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.CheckConstraint('quantity > 0', name='ck_order_item_quantity'),
    sa.CheckConstraint('unit_price_paise >= 0 AND line_total_paise >= 0', name='ck_order_item_amounts'),
    sa.ForeignKeyConstraint(['shop_id', 'menu_item_id'], ['menu_items.shop_id', 'menu_items.id'], name='fk_order_item_menu_shop'),
    sa.ForeignKeyConstraint(['shop_id', 'order_id'], ['orders.shop_id', 'orders.id'], name='fk_order_item_order_shop'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_order_items_order_id'), 'order_items', ['order_id'], unique=False)
    op.create_index(op.f('ix_order_items_shop_id'), 'order_items', ['shop_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_order_items_shop_id'), table_name='order_items')
    op.drop_index(op.f('ix_order_items_order_id'), table_name='order_items')
    op.drop_table('order_items')
    op.drop_index(op.f('ix_checkout_attempts_shop_id'), table_name='checkout_attempts')
    op.drop_index(op.f('ix_checkout_attempts_order_id'), table_name='checkout_attempts')
    op.drop_table('checkout_attempts')
    op.drop_index(op.f('ix_orders_shop_id'), table_name='orders')
    op.drop_table('orders')
    op.drop_index(op.f('ix_audit_logs_shop_id'), table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_index(op.f('ix_device_sessions_shop_id'), table_name='device_sessions')
    op.drop_table('device_sessions')
    op.drop_index(op.f('ix_users_shop_id'), table_name='users')
    op.drop_table('users')
    op.drop_index(op.f('ix_payment_webhook_events_shop_id'), table_name='payment_webhook_events')
    op.drop_table('payment_webhook_events')
    op.drop_index(op.f('ix_menu_items_shop_id'), table_name='menu_items')
    op.drop_table('menu_items')
    op.drop_table('daily_token_counters')
    op.drop_table('shops')
