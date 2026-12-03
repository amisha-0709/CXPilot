"""Unified internal schemas for products and reviews.

Every source (public dataset, CSV upload, live connector) is mapped into these
models. Original source fields are preserved in ``source_payload``; AI-generated
classifications are never stored here.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Product(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: str = Field(description="Internal product identifier")
    source: str
    source_product_id: str
    product_name: str | None = None
    brand: str | None = None
    product_category: str = Field(description="CXPilot segment, e.g. 'laptops'")
    source_category_path: list[str] = Field(default_factory=list)
    product_model: str | None = None
    first_available_date: date | None = Field(
        default=None, description="Source-reported first availability; proxy for launch date"
    )
    source_average_rating: float | None = None
    source_rating_count: int | None = Field(default=None, description="Star ratings shown on the listing")
    source_review_records: int | None = Field(
        default=None, description="Review records for this product in the source file"
    )
    workspace_id: str


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_id: str = Field(description="Deterministic internal identifier")
    source_review_id: str
    review_text: str = Field(description="Original review text, unmodified")
    review_text_clean: str = Field(description="Markup-stripped text used for analysis")
    review_title: str | None = None
    rating: float | None = Field(default=None, ge=1, le=5)
    review_date: datetime
    product_id: str
    product_name: str | None = None
    brand: str | None = None
    product_category: str | None = None
    product_model: str | None = None
    product_version: str | None = None
    country: str | None = Field(default=None, description="Only when the source provides it")
    language: str = Field(description="ISO 639-1 code, or 'und' when undetermined")
    language_confidence: float | None = None
    source: str
    verified_purchase: bool | None = None
    helpful_votes: int | None = None
    source_url: str | None = None
    reviewer_hash: str | None = Field(default=None, description="Pseudonymised reviewer id")
    word_count: int
    quality_flags: list[str] = Field(default_factory=list)
    imported_at: datetime
    import_batch_id: str
    workspace_id: str
    source_payload: dict[str, Any] = Field(
        default_factory=dict, description="Original source fields not mapped above"
    )
