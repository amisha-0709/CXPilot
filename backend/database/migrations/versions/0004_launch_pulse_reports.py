"""launch pulse reports

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03 12:07:54.316760
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0004'
down_revision: Union[str, None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('launch_reports',
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('report_id', sa.String(length=40), nullable=False),
    sa.Column('product_id', sa.String(length=100), nullable=False),
    sa.Column('product_label', sa.Text(), nullable=False),
    sa.Column('category', sa.String(length=100), nullable=False),
    sa.Column('launch_date', sa.Date(), nullable=False),
    sa.Column('launch_date_source', sa.String(length=20), nullable=False),
    sa.Column('window_end', sa.Date(), nullable=False),
    sa.Column('days_covered', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('metrics', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('peer_product_ids', sa.ARRAY(sa.String(length=100)), nullable=False),
    sa.Column('rules', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('tagger_version', sa.String(length=100), nullable=True),
    sa.Column('investigation_id', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.workspace_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workspace_id', 'report_id')
    )
    op.create_index('ix_launch_reports_ws_product', 'launch_reports', ['workspace_id', 'product_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_launch_reports_ws_product', table_name='launch_reports')
    op.drop_table('launch_reports')
