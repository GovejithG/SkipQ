"""voice quota attempts and telemetry

Revision ID: 0004
Revises: 0003
"""

from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'voice_daily_usage',
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('business_date', sa.Date(), nullable=False),
    sa.Column('requests', sa.Integer(), nullable=False),
    sa.CheckConstraint('requests > 0', name='ck_voice_request_count'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('shop_id', 'business_date'),
    )
    op.create_table(
        'voice_attempts',
    sa.Column('session_id', sa.String(length=32), nullable=False),
    sa.Column('request_key', sa.String(length=128), nullable=False),
    sa.Column('order_id', sa.String(length=32), nullable=True),
    sa.Column('state', sa.String(length=16), nullable=False),
    sa.Column('result', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('error_code', sa.String(length=40), nullable=True),
    sa.Column('asr_ms', sa.Integer(), nullable=True),
    sa.Column('llm_ms', sa.Integer(), nullable=True),
    sa.Column('tts_ms', sa.Integer(), nullable=True),
    sa.Column('tts_claimed', sa.Boolean(), nullable=False),
    sa.Column('was_manually_edited', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('id', sa.String(length=32), nullable=False),
    sa.ForeignKeyConstraint(['shop_id', 'order_id'], ['orders.shop_id', 'orders.id'], name='fk_voice_order_shop'),
    sa.ForeignKeyConstraint(['shop_id', 'session_id'], ['device_sessions.shop_id', 'device_sessions.id'], name='fk_voice_session_shop'),
    sa.ForeignKeyConstraint(['shop_id'], ['shops.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('shop_id', 'session_id', 'request_key', name='uq_voice_session_request'),
    )
    op.create_index(op.f('ix_voice_attempts_order_id'), 'voice_attempts', ['order_id'], unique=False)
    op.create_index(op.f('ix_voice_attempts_shop_id'), 'voice_attempts', ['shop_id'], unique=False)
    op.create_table(
        'voice_order_telemetry',
    sa.Column('shop_id', sa.String(length=32), nullable=False),
    sa.Column('order_id', sa.String(length=32), nullable=False),
    sa.Column('metrics', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['shop_id', 'order_id'], ['orders.shop_id', 'orders.id'], name='fk_voice_log_order_shop'),
    sa.PrimaryKeyConstraint('shop_id', 'order_id'),
    )


def downgrade() -> None:
    op.drop_table('voice_order_telemetry')
    op.drop_index(op.f('ix_voice_attempts_shop_id'), table_name='voice_attempts')
    op.drop_index(op.f('ix_voice_attempts_order_id'), table_name='voice_attempts')
    op.drop_table('voice_attempts')
    op.drop_table('voice_daily_usage')
