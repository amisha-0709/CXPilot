"""topic mentions and emerging-issue alerts

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-03 11:50:31.710722
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0003'
down_revision: Union[str, None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('alerts',
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('alert_id', sa.String(length=80), nullable=False),
    sa.Column('as_of', sa.Date(), nullable=False),
    sa.Column('scope_type', sa.String(length=20), nullable=False),
    sa.Column('scope_id', sa.String(length=100), nullable=False),
    sa.Column('scope_label', sa.Text(), nullable=False),
    sa.Column('topic', sa.String(length=50), nullable=False),
    sa.Column('recent_from', sa.Date(), nullable=False),
    sa.Column('baseline_from', sa.Date(), nullable=False),
    sa.Column('recent_reviews', sa.Integer(), nullable=False),
    sa.Column('recent_mentions', sa.Integer(), nullable=False),
    sa.Column('baseline_reviews', sa.Integer(), nullable=False),
    sa.Column('baseline_mentions', sa.Integer(), nullable=False),
    sa.Column('recent_rate', sa.Float(), nullable=False),
    sa.Column('baseline_rate', sa.Float(), nullable=False),
    sa.Column('rate_ratio', sa.Float(), nullable=False),
    sa.Column('p_value', sa.Float(), nullable=False),
    sa.Column('q_value', sa.Float(), nullable=False),
    sa.Column('tests_in_run', sa.Integer(), nullable=False),
    sa.Column('test', sa.String(length=100), nullable=False),
    sa.Column('tagger_version', sa.String(length=100), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('investigation_id', sa.String(length=64), nullable=True),
    sa.Column('evidence_review_ids', sa.ARRAY(sa.String(length=100)), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.workspace_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workspace_id', 'alert_id')
    )
    op.create_index('ix_alerts_ws_status', 'alerts', ['workspace_id', 'status'], unique=False)
    op.create_index('uq_alerts_ws_run_key', 'alerts', ['workspace_id', 'as_of', 'scope_type', 'scope_id', 'topic'], unique=True)
    op.create_table('topic_mentions',
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('review_id', sa.String(length=100), nullable=False),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('topic', sa.String(length=50), nullable=False),
    sa.Column('score', sa.Float(), nullable=False),
    sa.Column('tagger_version', sa.String(length=100), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id', 'review_id', 'chunk_index'], ['review_chunks.workspace_id', 'review_chunks.review_id', 'review_chunks.chunk_index'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workspace_id', 'review_id', 'chunk_index', 'topic')
    )
    op.create_index('ix_topic_mentions_ws_topic', 'topic_mentions', ['workspace_id', 'topic'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_topic_mentions_ws_topic', table_name='topic_mentions')
    op.drop_table('topic_mentions')
    op.drop_index('uq_alerts_ws_run_key', table_name='alerts')
    op.drop_index('ix_alerts_ws_status', table_name='alerts')
    op.drop_table('alerts')
