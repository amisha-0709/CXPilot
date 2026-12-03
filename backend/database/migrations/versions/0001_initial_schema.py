"""initial schema: workspaces, imports, products, reviews, review chunks

Revision ID: 0001
Revises: 
Create Date: 2026-12-03 07:16:02.298080
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import pgvector.sqlalchemy
from sqlalchemy.dialects import postgresql

revision: str = '0001'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table('workspaces',
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('workspace_id')
    )
    op.create_table('import_batches',
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('import_batch_id', sa.String(length=100), nullable=False),
    sa.Column('source', sa.String(length=100), nullable=False),
    sa.Column('dataset_id', sa.String(length=100), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('rows_received', sa.Integer(), nullable=False),
    sa.Column('rows_inserted', sa.Integer(), nullable=False),
    sa.Column('rows_skipped_existing', sa.Integer(), nullable=False),
    sa.Column('summary', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.workspace_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workspace_id', 'import_batch_id')
    )
    op.create_table('products',
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('product_id', sa.String(length=100), nullable=False),
    sa.Column('source', sa.String(length=100), nullable=False),
    sa.Column('source_product_id', sa.String(length=100), nullable=False),
    sa.Column('product_name', sa.Text(), nullable=True),
    sa.Column('brand', sa.String(length=200), nullable=True),
    sa.Column('product_category', sa.String(length=100), nullable=False),
    sa.Column('source_category_path', sa.ARRAY(sa.Text()), nullable=False),
    sa.Column('product_model', sa.String(length=200), nullable=True),
    sa.Column('first_available_date', sa.Date(), nullable=True),
    sa.Column('source_average_rating', sa.Float(), nullable=True),
    sa.Column('source_rating_count', sa.Integer(), nullable=True),
    sa.Column('source_review_records', sa.Integer(), nullable=True),
    sa.Column('import_batch_id', sa.String(length=100), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id'], ['workspaces.workspace_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workspace_id', 'product_id')
    )
    op.create_index('ix_products_ws_category', 'products', ['workspace_id', 'product_category'], unique=False)
    op.create_table('reviews',
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('review_id', sa.String(length=100), nullable=False),
    sa.Column('source_review_id', sa.String(length=300), nullable=False),
    sa.Column('product_id', sa.String(length=100), nullable=False),
    sa.Column('review_text', sa.Text(), nullable=False),
    sa.Column('review_text_clean', sa.Text(), nullable=False),
    sa.Column('review_title', sa.Text(), nullable=True),
    sa.Column('rating', sa.Float(), nullable=True),
    sa.Column('review_date', sa.DateTime(timezone=True), nullable=False),
    sa.Column('product_name', sa.Text(), nullable=True),
    sa.Column('brand', sa.String(length=200), nullable=True),
    sa.Column('product_category', sa.String(length=100), nullable=True),
    sa.Column('product_model', sa.String(length=200), nullable=True),
    sa.Column('product_version', sa.String(length=100), nullable=True),
    sa.Column('country', sa.String(length=2), nullable=True),
    sa.Column('language', sa.String(length=8), nullable=False),
    sa.Column('language_confidence', sa.Float(), nullable=True),
    sa.Column('source', sa.String(length=100), nullable=False),
    sa.Column('verified_purchase', sa.Boolean(), nullable=True),
    sa.Column('helpful_votes', sa.Integer(), nullable=True),
    sa.Column('source_url', sa.Text(), nullable=True),
    sa.Column('reviewer_hash', sa.String(length=32), nullable=True),
    sa.Column('word_count', sa.Integer(), nullable=False),
    sa.Column('quality_flags', sa.ARRAY(sa.String(length=50)), nullable=False),
    sa.Column('imported_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('import_batch_id', sa.String(length=100), nullable=False),
    sa.Column('source_payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('embedded_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['workspace_id', 'product_id'], ['products.workspace_id', 'products.product_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workspace_id', 'review_id')
    )
    op.create_index('ix_reviews_ws_category', 'reviews', ['workspace_id', 'product_category'], unique=False)
    op.create_index('ix_reviews_ws_date', 'reviews', ['workspace_id', 'review_date'], unique=False)
    op.create_index('ix_reviews_ws_product_date', 'reviews', ['workspace_id', 'product_id', 'review_date'], unique=False)
    op.create_table('review_chunks',
    sa.Column('workspace_id', sa.String(length=64), nullable=False),
    sa.Column('review_id', sa.String(length=100), nullable=False),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('start_char', sa.Integer(), nullable=True),
    sa.Column('end_char', sa.Integer(), nullable=True),
    sa.Column('text_tsv', postgresql.TSVECTOR(), sa.Computed("to_tsvector('english', text)", persisted=True), nullable=True),
    sa.Column('embedding', pgvector.sqlalchemy.vector.VECTOR(dim=384), nullable=False),
    sa.Column('embedding_model', sa.String(length=200), nullable=False),
    sa.ForeignKeyConstraint(['workspace_id', 'review_id'], ['reviews.workspace_id', 'reviews.review_id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('workspace_id', 'review_id', 'chunk_index')
    )
    op.create_index('ix_review_chunks_embedding_hnsw', 'review_chunks', ['embedding'], unique=False, postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'})
    op.create_index('ix_review_chunks_text_tsv', 'review_chunks', ['text_tsv'], unique=False, postgresql_using='gin')


def downgrade() -> None:
    op.drop_index('ix_review_chunks_text_tsv', table_name='review_chunks', postgresql_using='gin')
    op.drop_index('ix_review_chunks_embedding_hnsw', table_name='review_chunks', postgresql_using='hnsw', postgresql_ops={'embedding': 'vector_cosine_ops'})
    op.drop_table('review_chunks')
    op.drop_index('ix_reviews_ws_product_date', table_name='reviews')
    op.drop_index('ix_reviews_ws_date', table_name='reviews')
    op.drop_index('ix_reviews_ws_category', table_name='reviews')
    op.drop_table('reviews')
    op.drop_index('ix_products_ws_category', table_name='products')
    op.drop_table('products')
    op.drop_table('import_batches')
    op.drop_table('workspaces')
