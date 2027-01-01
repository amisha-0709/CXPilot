"""SQLAlchemy models. Workspace id is part of every primary key so that records
from different workspaces can never be joined or returned together by accident.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    Boolean,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    func,
    or_,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIM = 384


class Base(DeclarativeBase):
    pass


class Workspace(Base):
    __tablename__ = "workspaces"

    workspace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ImportBatch(Base):
    __tablename__ = "import_batches"

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE"), primary_key=True
    )
    import_batch_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    source: Mapped[str] = mapped_column(String(100))
    dataset_id: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20))  # running | completed | failed
    rows_received: Mapped[int] = mapped_column(Integer, default=0)
    rows_inserted: Mapped[int] = mapped_column(Integer, default=0)
    rows_skipped_existing: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProductRecord(Base):
    __tablename__ = "products"

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE"), primary_key=True
    )
    product_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    source: Mapped[str] = mapped_column(String(100))
    source_product_id: Mapped[str] = mapped_column(String(100))
    product_name: Mapped[str | None] = mapped_column(Text)
    brand: Mapped[str | None] = mapped_column(String(200))
    product_category: Mapped[str] = mapped_column(String(100))
    source_category_path: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    product_model: Mapped[str | None] = mapped_column(String(200))
    first_available_date: Mapped[date | None] = mapped_column(Date)
    source_average_rating: Mapped[float | None] = mapped_column(Float)
    source_rating_count: Mapped[int | None] = mapped_column(Integer)
    source_review_records: Mapped[int | None] = mapped_column(Integer)
    import_batch_id: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_products_ws_category", "workspace_id", "product_category"),)


class ReviewRecord(Base):
    __tablename__ = "reviews"

    workspace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    review_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    source_review_id: Mapped[str] = mapped_column(String(300))
    product_id: Mapped[str] = mapped_column(String(100))
    review_text: Mapped[str] = mapped_column(Text)
    review_text_clean: Mapped[str] = mapped_column(Text)
    review_title: Mapped[str | None] = mapped_column(Text)
    rating: Mapped[float | None] = mapped_column(Float)
    review_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    product_name: Mapped[str | None] = mapped_column(Text)
    brand: Mapped[str | None] = mapped_column(String(200))
    product_category: Mapped[str | None] = mapped_column(String(100))
    product_model: Mapped[str | None] = mapped_column(String(200))
    product_version: Mapped[str | None] = mapped_column(String(100))
    country: Mapped[str | None] = mapped_column(String(2))
    language: Mapped[str] = mapped_column(String(8))
    language_confidence: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(100))
    verified_purchase: Mapped[bool | None] = mapped_column(Boolean)
    helpful_votes: Mapped[int | None] = mapped_column(Integer)
    source_url: Mapped[str | None] = mapped_column(Text)
    reviewer_hash: Mapped[str | None] = mapped_column(String(32))
    word_count: Mapped[int] = mapped_column(Integer)
    quality_flags: Mapped[list[str]] = mapped_column(ARRAY(String(50)), default=list)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    import_batch_id: Mapped[str] = mapped_column(String(100))
    source_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    translated_by: Mapped[str | None] = mapped_column(String(200))  # the model that translated its passages

    @hybrid_property
    def analysed(self) -> bool:
        """The topic model can read it: written in English, or translated. Only these count, in every rate and total."""
        return self.language == "en" or self.translated_by is not None

    @analysed.inplace.expression
    @classmethod
    def _analysed(cls):
        return or_(cls.language == "en", cls.translated_by.is_not(None))

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "product_id"],
            ["products.workspace_id", "products.product_id"],
            ondelete="CASCADE",
        ),
        Index("ix_reviews_ws_product_date", "workspace_id", "product_id", "review_date"),
        Index("ix_reviews_ws_date", "workspace_id", "review_date"),
        Index("ix_reviews_ws_category", "workspace_id", "product_category"),
    )


class ReviewChunk(Base):
    """A 1-3 sentence passage of a review (or its title) with its embedding."""

    __tablename__ = "review_chunks"

    workspace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    review_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    chunk_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    text: Mapped[str] = mapped_column(Text)  # the customer's own words
    text_en: Mapped[str | None] = mapped_column(Text)  # machine translation, for the models only: never shown as a quote
    start_char: Mapped[int | None] = mapped_column(Integer)
    end_char: Mapped[int | None] = mapped_column(Integer)
    text_tsv = mapped_column(TSVECTOR, Computed("to_tsvector('english', text)", persisted=True))
    embedding = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200))

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "review_id"],
            ["reviews.workspace_id", "reviews.review_id"],
            ondelete="CASCADE",
        ),
        Index("ix_review_chunks_text_tsv", "text_tsv", postgresql_using="gin"),
        Index(
            "ix_review_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


INVESTIGATION_STATUSES = ("running", "awaiting_approval", "completed", "insufficient_evidence", "failed")
ACTION_STATUSES = (
    "new",
    "pending_approval",
    "approved",
    "assigned",
    "in_progress",
    "resolved",
    "rejected",
    "reopened",
)


class Investigation(Base):
    """One run of the LangGraph investigation workflow (thread id = investigation_id)."""

    __tablename__ = "investigations"

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE"), primary_key=True
    )
    investigation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    question: Mapped[str] = mapped_column(Text)
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(30))
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    evidence_review_ids: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    model: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Action(Base):
    """A trackable corrective action linked to an insight and its evidence."""

    __tablename__ = "actions"

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE"), primary_key=True
    )
    action_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    investigation_id: Mapped[str | None] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    department: Mapped[str] = mapped_column(String(100))
    suggested_owner: Mapped[str | None] = mapped_column(String(200))
    priority: Mapped[str] = mapped_column(String(10))  # low | medium | high | critical
    next_step: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30))
    due_date: Mapped[date | None] = mapped_column(Date)
    evidence_review_ids: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    resolution_notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (Index("ix_actions_ws_status", "workspace_id", "status"),)


class ActionEvent(Base):
    """Append-only audit trail for actions: proposals, approvals, status changes."""

    __tablename__ = "action_events"

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(String(64))
    action_id: Mapped[str] = mapped_column(String(80))
    event_type: Mapped[str] = mapped_column(String(30))
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str | None] = mapped_column(String(30))
    actor: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "action_id"], ["actions.workspace_id", "actions.action_id"], ondelete="CASCADE"
        ),
        Index("ix_action_events_ws_action", "workspace_id", "action_id"),
    )


class TopicMention(Base):
    """A complaint topic detected in one review passage by the topic tagger."""

    __tablename__ = "topic_mentions"

    workspace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    review_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    chunk_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic: Mapped[str] = mapped_column(String(50), primary_key=True)
    score: Mapped[float] = mapped_column(Float)
    tagger_version: Mapped[str] = mapped_column(String(100))

    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "review_id", "chunk_index"],
            ["review_chunks.workspace_id", "review_chunks.review_id", "review_chunks.chunk_index"],
            ondelete="CASCADE",
        ),
        Index("ix_topic_mentions_ws_topic", "workspace_id", "topic"),
    )


ALERT_STATUSES = ("open", "investigating", "dismissed", "resolved")


class Alert(Base):
    """An emerging-issue alert: a complaint topic whose rate rose significantly versus its baseline.

    Stores the full test inputs so every alert can be re-checked by hand."""

    __tablename__ = "alerts"

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE"), primary_key=True
    )
    alert_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    as_of: Mapped[date] = mapped_column(Date)
    scope_type: Mapped[str] = mapped_column(String(20))  # product | category
    scope_id: Mapped[str] = mapped_column(String(100))
    scope_label: Mapped[str] = mapped_column(Text)
    topic: Mapped[str] = mapped_column(String(50))
    recent_from: Mapped[date] = mapped_column(Date)
    baseline_from: Mapped[date] = mapped_column(Date)
    recent_reviews: Mapped[int] = mapped_column(Integer)
    recent_mentions: Mapped[int] = mapped_column(Integer)
    baseline_reviews: Mapped[int] = mapped_column(Integer)
    baseline_mentions: Mapped[int] = mapped_column(Integer)
    recent_rate: Mapped[float] = mapped_column(Float)
    baseline_rate: Mapped[float] = mapped_column(Float)
    rate_ratio: Mapped[float] = mapped_column(Float)
    p_value: Mapped[float] = mapped_column(Float)
    q_value: Mapped[float] = mapped_column(Float)
    tests_in_run: Mapped[int] = mapped_column(Integer)
    test: Mapped[str] = mapped_column(String(100))
    tagger_version: Mapped[str] = mapped_column(String(100))
    # Last as-of month in which this issue still tested significant (the alert's episode).
    last_significant_as_of: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="open")
    investigation_id: Mapped[str | None] = mapped_column(String(64))
    evidence_review_ids: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_alerts_ws_status", "workspace_id", "status"),
        Index("uq_alerts_ws_run_key", "workspace_id", "as_of", "scope_type", "scope_id", "topic", unique=True),
    )


LAUNCH_REPORT_STATUSES = ("ok", "no_baseline", "insufficient_data")


class LaunchReport(Base):
    """A Launch Pulse report: a product's first N days versus age-matched category peers."""

    __tablename__ = "launch_reports"

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.workspace_id", ondelete="CASCADE"), primary_key=True
    )
    report_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    product_id: Mapped[str] = mapped_column(String(100))
    product_label: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(100))
    launch_date: Mapped[date] = mapped_column(Date)
    launch_date_source: Mapped[str] = mapped_column(String(20))  # listing | first_review
    window_end: Mapped[date] = mapped_column(Date)
    days_covered: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    metrics: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    peer_product_ids: Mapped[list[str]] = mapped_column(ARRAY(String(100)), default=list)
    rules: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    tagger_version: Mapped[str | None] = mapped_column(String(100))
    investigation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (Index("ix_launch_reports_ws_product", "workspace_id", "product_id"),)
