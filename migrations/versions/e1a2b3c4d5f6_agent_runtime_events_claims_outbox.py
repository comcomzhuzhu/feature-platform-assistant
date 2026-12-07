"""agent runtime events, claims and handoff outbox

Revision ID: e1a2b3c4d5f6
Revises: b3e7d1c9a5f2
Create Date: 2026-12-03 10:00:00.000000

仅 DDL + 历史回填：
- runs 增加 trace/dispatch/lease/outcome 字段；
- citations 增加 evidence_kind/visibility/trust/observed_at/tool_call_id；
- 新增 run_events / answer_claims / claim_citations / handoff_outbox。

历史数据：runs.trace_id 回填 turn_id；citations 新增字段回填 LEGACY，
observed_at 回填原 created_at，不推定历史证据公开或可信。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e1a2b3c4d5f6'
down_revision: Union[str, Sequence[str], None] = 'b3e7d1c9a5f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('trace_id', sa.String(length=64), nullable=True))
        batch_op.add_column(
            sa.Column('execution_dispatched_at', sa.DateTime(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('execution_request_id', sa.String(length=64), nullable=True)
        )
        batch_op.add_column(sa.Column('lease_token', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('outcome_type', sa.String(length=24), nullable=True))
        batch_op.add_column(sa.Column('handoff_reason', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('diagnostics', sa.JSON(), nullable=True))
        batch_op.create_index('ix_runs_trace_id', ['trace_id'], unique=False)
        batch_op.create_index(
            'uq_runs_execution_request',
            ['execution_request_id'],
            unique=True,
            sqlite_where=sa.text('execution_request_id IS NOT NULL'),
            postgresql_where=sa.text('execution_request_id IS NOT NULL'),
        )

    op.execute("UPDATE runs SET trace_id = turn_id WHERE trace_id IS NULL")

    with op.batch_alter_table('citations', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'evidence_kind', sa.String(length=30), nullable=False,
                server_default='LEGACY',
            )
        )
        batch_op.add_column(
            sa.Column(
                'visibility', sa.String(length=30), nullable=False,
                server_default='LEGACY_UNKNOWN',
            )
        )
        batch_op.add_column(
            sa.Column(
                'trust', sa.String(length=20), nullable=False,
                server_default='UNVERIFIED',
            )
        )
        batch_op.add_column(
            sa.Column(
                'observed_at', sa.DateTime(), nullable=False,
                server_default=sa.text('CURRENT_TIMESTAMP'),
            )
        )
        batch_op.add_column(sa.Column('tool_call_id', sa.String(length=64), nullable=True))

    op.execute("UPDATE citations SET observed_at = created_at")

    op.create_table(
        'run_events',
        sa.Column('event_id', sa.String(length=64), nullable=False),
        sa.Column('turn_id', sa.String(length=64), nullable=False),
        sa.Column('run_id', sa.String(length=64), nullable=False),
        sa.Column('attempt_no', sa.Integer(), nullable=False),
        sa.Column('client_seq', sa.Integer(), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('event_type', sa.String(length=40), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['turn_id'], ['turns.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['run_id'], ['runs.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('event_id'),
    )
    op.create_index('ix_run_events_turn_id', 'run_events', ['turn_id'], unique=False)
    op.create_index('ix_run_events_run_id', 'run_events', ['run_id'], unique=False)
    op.create_index(
        'uq_run_events_run_client_seq', 'run_events', ['run_id', 'client_seq'], unique=True
    )
    op.create_index(
        'uq_run_events_turn_seq', 'run_events', ['turn_id', 'seq'], unique=True
    )
    op.create_index('ix_run_events_turn_seq', 'run_events', ['turn_id', 'seq'], unique=False)
    op.create_index(
        'ix_run_events_run_client_seq', 'run_events', ['run_id', 'client_seq'], unique=False
    )
    op.create_index(
        'ix_run_events_type_created', 'run_events', ['event_type', 'created_at'], unique=False
    )

    op.create_table(
        'answer_claims',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('run_id', sa.String(length=64), nullable=False),
        sa.Column('claim_id', sa.String(length=64), nullable=False),
        sa.Column('kind', sa.String(length=32), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['runs.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_answer_claims_run_id', 'answer_claims', ['run_id'], unique=False)
    op.create_index(
        'uq_answer_claims_run_claim', 'answer_claims', ['run_id', 'claim_id'], unique=True
    )
    op.create_index(
        'uq_answer_claims_run_position',
        'answer_claims',
        ['run_id', 'position'],
        unique=True,
    )
    op.create_index(
        'ix_answer_claims_run_position',
        'answer_claims',
        ['run_id', 'position'],
        unique=False,
    )
    op.create_index('ix_answer_claims_kind', 'answer_claims', ['kind'], unique=False)

    op.create_table(
        'claim_citations',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('answer_claim_id', sa.String(length=64), nullable=False),
        sa.Column('citation_id', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['answer_claim_id'], ['answer_claims.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['citation_id'], ['citations.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_claim_citations_answer_claim_id',
        'claim_citations',
        ['answer_claim_id'],
        unique=False,
    )
    op.create_index(
        'ix_claim_citations_citation', 'claim_citations', ['citation_id'], unique=False
    )
    op.create_index(
        'uq_claim_citations_claim_citation',
        'claim_citations',
        ['answer_claim_id', 'citation_id'],
        unique=True,
    )

    op.create_table(
        'handoff_outbox',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('idempotency_key', sa.String(length=160), nullable=False),
        sa.Column('run_id', sa.String(length=64), nullable=False),
        sa.Column('turn_id', sa.String(length=64), nullable=False),
        sa.Column('conversation_id', sa.String(length=64), nullable=False),
        sa.Column('payload', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('available_at', sa.DateTime(), nullable=False),
        sa.Column('locked_until', sa.DateTime(), nullable=True),
        sa.Column('ticket_id', sa.String(length=64), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['runs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['turn_id'], ['turns.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['conversation_id'], ['conversations.id'], ondelete='CASCADE'
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('idempotency_key'),
        sa.UniqueConstraint('run_id'),
    )
    op.create_index(
        'ix_handoff_outbox_status_available',
        'handoff_outbox',
        ['status', 'available_at'],
        unique=False,
    )
    op.create_index(
        'ix_handoff_outbox_status_locked',
        'handoff_outbox',
        ['status', 'locked_until'],
        unique=False,
    )
    op.create_index(
        'ix_handoff_outbox_conversation_created',
        'handoff_outbox',
        ['conversation_id', 'created_at'],
        unique=False,
    )
    op.create_index('ix_handoff_outbox_turn_id', 'handoff_outbox', ['turn_id'], unique=False)
    op.create_index(
        'ix_handoff_outbox_conversation_id',
        'handoff_outbox',
        ['conversation_id'],
        unique=False,
    )
    op.create_index('ix_handoff_outbox_status', 'handoff_outbox', ['status'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table('handoff_outbox')
    op.drop_table('claim_citations')
    op.drop_table('answer_claims')
    op.drop_table('run_events')

    with op.batch_alter_table('citations', schema=None) as batch_op:
        batch_op.drop_column('tool_call_id')
        batch_op.drop_column('observed_at')
        batch_op.drop_column('trust')
        batch_op.drop_column('visibility')
        batch_op.drop_column('evidence_kind')

    with op.batch_alter_table('runs', schema=None) as batch_op:
        batch_op.drop_index('uq_runs_execution_request')
        batch_op.drop_index('ix_runs_trace_id')
        batch_op.drop_column('diagnostics')
        batch_op.drop_column('handoff_reason')
        batch_op.drop_column('outcome_type')
        batch_op.drop_column('lease_token')
        batch_op.drop_column('execution_request_id')
        batch_op.drop_column('execution_dispatched_at')
        batch_op.drop_column('trace_id')
