"""commerce checkout and settlement

Revision ID: 0003
Revises: 0002
"""

from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'commerce_operations',
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('action', sa.String(length=32), nullable=False),
    sa.Column('actor', sa.String(length=32), nullable=False),
    sa.Column('key', sa.String(length=128), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('response', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('shop_id', 'action', 'actor', 'key'),
    )
    op.create_table(
        'commerce_events',
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('position', sa.BigInteger(), nullable=False),
    sa.Column('order_id', sa.String(length=32), nullable=True),
    sa.Column('event_type', sa.String(length=40), nullable=False),
    sa.Column('data', sa.JSON(), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['shop_id', 'order_id'], ['orders.shop_id', 'orders.id'], name='fk_commerce_event_order'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('shop_id', 'position'),
    )
    op.create_table(
        'payment_records',
    sa.Column('order_id', sa.String(length=32), nullable=False),
    sa.Column('settled_order_id', sa.String(length=32), nullable=True),
    sa.Column('provider', sa.String(length=32), nullable=False),
    sa.Column('provider_account_id', sa.String(length=96), nullable=False),
    sa.Column('payment_id', sa.String(length=96), nullable=False),
    sa.Column('amount_paise', sa.Integer(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('outcome', sa.String(length=32), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.CheckConstraint('amount_paise > 0', name='ck_payment_record_amount'),
    sa.CheckConstraint('settled_order_id IS NULL OR settled_order_id = order_id', name='ck_payment_record_settlement'),
    sa.ForeignKeyConstraint(['shop_id', 'order_id'], ['orders.shop_id', 'orders.id'], name='fk_payment_record_order'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('provider', 'provider_account_id', 'payment_id', name='uq_provider_payment'),
    sa.UniqueConstraint('shop_id', 'id', name='uq_payment_record_shop'),
    sa.UniqueConstraint('shop_id', 'settled_order_id', name='uq_paid_order'),
    )
    op.create_index(op.f('ix_payment_records_order_id'), 'payment_records', ['order_id'], unique=False)
    op.create_index(op.f('ix_payment_records_shop_id'), 'payment_records', ['shop_id'], unique=False)
    op.create_table(
        'refund_jobs',
    sa.Column('payment_record_id', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('provider_refund_id', sa.String(length=96), nullable=True),
    sa.Column('reason', sa.String(length=40), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.ForeignKeyConstraint(['shop_id', 'payment_record_id'], ['payment_records.shop_id', 'payment_records.id'], name='fk_refund_job_payment'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('shop_id', 'payment_record_id', name='uq_refund_job_payment'),
    )
    op.create_index(op.f('ix_refund_jobs_shop_id'), 'refund_jobs', ['shop_id'], unique=False)
    op.create_index(op.f('ix_refund_jobs_status'), 'refund_jobs', ['status'], unique=False)
    op.add_column('checkout_attempts', sa.Column('display_url', sa.Text(), nullable=True))
    op.add_column('checkout_attempts', sa.Column('last_polled_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('checkout_attempts', sa.Column('provider_credited', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('checkout_attempts', sa.Column('close_requested', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('menu_items', sa.Column('tax_bps', sa.Integer(), server_default='0', nullable=False))
    op.add_column('order_items', sa.Column('takeaway', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('order_items', sa.Column('parcel_paise', sa.Integer(), server_default='0', nullable=False))
    op.add_column('order_items', sa.Column('tax_paise', sa.Integer(), server_default='0', nullable=False))
    op.add_column('shops', sa.Column('event_position', sa.BigInteger(), server_default='0', nullable=False))


def downgrade() -> None:
    op.drop_column('shops', 'event_position')
    op.drop_column('order_items', 'tax_paise')
    op.drop_column('order_items', 'parcel_paise')
    op.drop_column('order_items', 'takeaway')
    op.drop_column('menu_items', 'tax_bps')
    op.drop_column('checkout_attempts', 'close_requested')
    op.drop_column('checkout_attempts', 'provider_credited')
    op.drop_column('checkout_attempts', 'last_polled_at')
    op.drop_column('checkout_attempts', 'display_url')
    op.drop_index(op.f('ix_refund_jobs_status'), table_name='refund_jobs')
    op.drop_index(op.f('ix_refund_jobs_shop_id'), table_name='refund_jobs')
    op.drop_table('refund_jobs')
    op.drop_index(op.f('ix_payment_records_shop_id'), table_name='payment_records')
    op.drop_index(op.f('ix_payment_records_order_id'), table_name='payment_records')
    op.drop_table('payment_records')
    op.drop_table('commerce_events')
    op.drop_table('commerce_operations')
