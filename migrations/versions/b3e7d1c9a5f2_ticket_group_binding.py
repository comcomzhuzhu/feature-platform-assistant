"""ticket group binding

Revision ID: b3e7d1c9a5f2
Revises: f1a3b5c7d9e2
Create Date: 2026-12-02 10:00:00.000000

仅 DDL：工单群绑定字段、owner 可空、chat_id 部分唯一索引。
不处理历史工单，残留行 chat_id 保持 NULL，不参与工单群路由。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b3e7d1c9a5f2'
down_revision: Union[str, Sequence[str], None] = 'f1a3b5c7d9e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('tickets', schema=None) as batch_op:
        batch_op.add_column(sa.Column('chat_id', sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column('group_name', sa.String(length=200), nullable=True))
        batch_op.add_column(
            sa.Column(
                'bind_status',
                sa.String(length=20),
                nullable=False,
                server_default='PENDING',
            )
        )
        batch_op.add_column(sa.Column('bind_source', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('bound_at', sa.DateTime(), nullable=True))
        batch_op.alter_column(
            'owner_user_id',
            existing_type=sa.String(length=64),
            nullable=True,
        )
        batch_op.create_index(
            'uq_tickets_chat_id',
            ['chat_id'],
            unique=True,
            sqlite_where=sa.text('chat_id IS NOT NULL'),
            postgresql_where=sa.text('chat_id IS NOT NULL'),
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('tickets', schema=None) as batch_op:
        batch_op.drop_index('uq_tickets_chat_id')
        batch_op.alter_column(
            'owner_user_id',
            existing_type=sa.String(length=64),
            nullable=False,
        )
        batch_op.drop_column('bound_at')
        batch_op.drop_column('bind_source')
        batch_op.drop_column('bind_status')
        batch_op.drop_column('group_name')
        batch_op.drop_column('chat_id')
