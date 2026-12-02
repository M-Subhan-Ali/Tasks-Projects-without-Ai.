"""create webhook_outbox (reliable webhooks, the outbox pattern)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-02 12:00:00.000000

Before: events were sent by a FastAPI background task AFTER the response, from
memory. A restart, a crash or a long receiver outage lost them for good.
After: every user change writes one webhook_outbox row per matching
subscription IN THE SAME TRANSACTION. scripts/webhook_worker.py sends them.

A new table only: no existing row is changed. Downgrading drops the table, so
events still waiting in it would be lost: it is refused while any are pending.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('webhook_outbox',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('subscription_id', sa.Integer(), nullable=False),
    sa.Column('event_id', sa.String(length=36), nullable=False),
    sa.Column('event', sa.String(length=50), nullable=False),
    sa.Column('payload', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='pending', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('locked_by', sa.String(length=36), nullable=True),
    sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('pending', 'sent', 'failed')", name='ck_webhook_outbox_status'),
    sa.ForeignKeyConstraint(['subscription_id'], ['webhook_subscriptions.id'], name='fk_webhook_outbox_subscription_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('event_id', 'subscription_id', name='uq_webhook_outbox_event_subscription')
    )
    op.create_index('ix_webhook_outbox_due', 'webhook_outbox', ['status', 'next_attempt_at'], unique=False)
    op.create_index('ix_webhook_outbox_subscription_id', 'webhook_outbox', ['subscription_id'], unique=False)


def downgrade() -> None:
    """Drop webhook_outbox. Refused while events are still waiting to be sent."""
    pending = op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM webhook_outbox WHERE status = 'pending'")
    ).scalar_one()
    if pending:
        raise RuntimeError(
            f"Cannot downgrade: {pending} webhook event(s) are still pending. "
            "Let the worker send them (or wait until they fail) first."
        )

    op.drop_index('ix_webhook_outbox_subscription_id', table_name='webhook_outbox')
    op.drop_index('ix_webhook_outbox_due', table_name='webhook_outbox')
    op.drop_table('webhook_outbox')
