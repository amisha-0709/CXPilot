"""Hindi reviews: the English a passage was translated into, and which model did it

Revision ID: 0006
Revises: 0005
Create Date: 2027-01-01 17:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = '0006'
down_revision: Union[str, None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('reviews', sa.Column('translated_by', sa.String(200), nullable=True))
    op.add_column('review_chunks', sa.Column('text_en', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('review_chunks', 'text_en')
    op.drop_column('reviews', 'translated_by')
