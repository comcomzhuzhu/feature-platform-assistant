"""add turn_messages input snapshot

Revision ID: d8f2a4c6b1e9
Revises: c4a8e1f9d2b7
Create Date: 2026-11-27 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd8f2a4c6b1e9'
down_revision: Union[str, Sequence[str], None] = 'c4a8e1f9d2b7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'turn_messages',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('turn_id', sa.String(length=64), nullable=False),
        sa.Column('message_id', sa.String(length=64), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('sender_ref', sa.String(length=64), nullable=True),
        sa.Column('sender_name', sa.String(length=128), nullable=True),
        sa.Column('excerpt', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['message_id'], ['messages.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['turn_id'], ['turns.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('turn_messages', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_turn_messages_message_id'), ['message_id'], unique=False
        )
        batch_op.create_index(
            batch_op.f('ix_turn_messages_turn_id'), ['turn_id'], unique=False
        )
        batch_op.create_index(
            'uq_turn_messages_turn_message',
            ['turn_id', 'message_id'],
            unique=True,
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('turn_messages', schema=None) as batch_op:
        batch_op.drop_index('uq_turn_messages_turn_message')
        batch_op.drop_index(batch_op.f('ix_turn_messages_turn_id'))
        batch_op.drop_index(batch_op.f('ix_turn_messages_message_id'))
    op.drop_table('turn_messages')
