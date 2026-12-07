"""ticket requester union index

Revision ID: a1c2d3e4f5b6
Revises: f6b7c8d9e0a1
Create Date: 2026-12-05 16:00:00.000000

仅 DDL：为 ``tickets.requester_union_id`` 增加普通索引。
工单只读接口用 ``owner_user_id == :uid OR requester_union_id == :uid`` 查询，
该列此前无索引，OR 条件在 PostgreSQL 上只能走全表扫描。
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'a1c2d3e4f5b6'
down_revision: Union[str, Sequence[str], None] = 'f6b7c8d9e0a1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('tickets', schema=None) as batch_op:
        batch_op.create_index(
            'ix_tickets_requester_union_id', ['requester_union_id'], unique=False
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('tickets', schema=None) as batch_op:
        batch_op.drop_index('ix_tickets_requester_union_id')
