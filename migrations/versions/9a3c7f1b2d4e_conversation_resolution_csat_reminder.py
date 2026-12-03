"""conversation resolution, csat and reminder fields

Revision ID: 9a3c7f1b2d4e
Revises: cd2bb5bb5ef4
Create Date: 2026-11-26 21:30:00.000000

新增会话解决归属、转人工桥接、两段式超时与满意度字段；
消息表新增出站投递目标（回复某条消息 / 主动发到某个群）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9a3c7f1b2d4e'
down_revision: Union[str, Sequence[str], None] = 'cd2bb5bb5ef4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.add_column(sa.Column('resolution', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('resolved_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('resolved_by', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('handoff_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('handoff_ref', sa.String(length=160), nullable=True))
        batch_op.add_column(
            sa.Column('reminder_count', sa.Integer(), nullable=False, server_default='0')
        )
        batch_op.add_column(sa.Column('last_reminded_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('next_reminder_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('csat_requested_at', sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column('csat_score', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('csat_comment', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('csat_submitted_at', sa.DateTime(), nullable=True))
        batch_op.create_index(
            batch_op.f('ix_conversations_status_next_reminder'),
            ['status', 'next_reminder_at'],
            unique=False,
        )

    with op.batch_alter_table('messages', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('reply_external_message_id', sa.String(length=128), nullable=True)
        )
        batch_op.add_column(sa.Column('delivery_chat_id', sa.String(length=128), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('messages', schema=None) as batch_op:
        batch_op.drop_column('delivery_chat_id')
        batch_op.drop_column('reply_external_message_id')

    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_conversations_status_next_reminder'))
        batch_op.drop_column('csat_submitted_at')
        batch_op.drop_column('csat_comment')
        batch_op.drop_column('csat_score')
        batch_op.drop_column('csat_requested_at')
        batch_op.drop_column('next_reminder_at')
        batch_op.drop_column('last_reminded_at')
        batch_op.drop_column('reminder_count')
        batch_op.drop_column('handoff_ref')
        batch_op.drop_column('handoff_at')
        batch_op.drop_column('resolved_by')
        batch_op.drop_column('resolved_at')
        batch_op.drop_column('resolution')
