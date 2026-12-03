"""alert episodes: last month an alerted issue was still significant

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03 18:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0005'
down_revision: Union[str, None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('alerts', sa.Column('last_significant_as_of', sa.Date(), nullable=True))
    op.execute("update alerts set last_significant_as_of = as_of")


def downgrade() -> None:
    op.drop_column('alerts', 'last_significant_as_of')
