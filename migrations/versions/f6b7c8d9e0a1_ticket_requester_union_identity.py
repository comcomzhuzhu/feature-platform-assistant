"""ticket requester union identity

Revision ID: f6b7c8d9e0a1
Revises: e1a2b3c4d5f6
Create Date: 2026-12-05 10:00:00.000000

仅 DDL：
- conversations 增加 owner_union_id；
- tickets 增加 requester_union_id / requester_name / oncall_union_ids / group_created_at；
- messages、turn_messages 增加 sender_union_id。
不回填历史数据；历史工单/会话/消息的 union_id 保持 NULL，触发与鉴权回退原 open_id。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f6b7c8d9e0a1'
down_revision: Union[str, Sequence[str], None] = 'e1a2b3c4d5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('owner_union_id', sa.String(length=64), nullable=True)
        )
        batch_op.create_index(
            'ix_conversations_owner_union_id', ['owner_union_id'], unique=False
        )

    with op.batch_alter_table('tickets', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('requester_union_id', sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column('requester_name', sa.String(length=128), nullable=True)
        )
        batch_op.add_column(sa.Column('oncall_union_ids', sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column('group_created_at', sa.DateTime(), nullable=True))

    with op.batch_alter_table('messages', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('sender_union_id', sa.String(length=64), nullable=True)
        )
        batch_op.create_index(
            'ix_messages_sender_union_id', ['sender_union_id'], unique=False
        )

    with op.batch_alter_table('turn_messages', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('sender_union_id', sa.String(length=64), nullable=True)
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('conversations', schema=None) as batch_op:
        batch_op.drop_index('ix_conversations_owner_union_id')
        batch_op.drop_column('owner_union_id')

    with op.batch_alter_table('turn_messages', schema=None) as batch_op:
        batch_op.drop_column('sender_union_id')

    with op.batch_alter_table('messages', schema=None) as batch_op:
        batch_op.drop_index('ix_messages_sender_union_id')
        batch_op.drop_column('sender_union_id')

    with op.batch_alter_table('tickets', schema=None) as batch_op:
        batch_op.drop_column('group_created_at')
        batch_op.drop_column('oncall_union_ids')
        batch_op.drop_column('requester_name')
        batch_op.drop_column('requester_union_id')
