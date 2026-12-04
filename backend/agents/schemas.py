"""Structured inputs and outputs of the investigation workflow.

The LLM only ever returns these Pydantic models (no free-form tool use). Evidence
is referenced by short labels (E1, E2, ...) that the workflow maps back to real
review ids, so a citation can always be verified.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

RatingFocus = Literal["negative", "positive", "all"]
Priority = Literal["low", "medium", "high", "critical"]
Confidence = Literal["low", "medium", "high"]


class InvestigationScope(BaseModel):
    """Filters that bound which reviews the investigation may use."""

    product_ids: list[str] = Field(default_factory=list)
    product_category: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    rating_focus: RatingFocus = "all"


class RetrievalPlan(BaseModel):
    """Planner output: how to search the review database for this question."""

    search_queries: list[str] = Field(
        min_length=1, max_length=3, description="1-3 short search phrases describing what customers would write"
    )
    product_ids: list[str] = Field(
        default_factory=list, description="Only ids from the product catalogue; empty means all products"
    )
    product_category: str | None = Field(default=None, description="One of the listed segments, or null")
    date_from: date | None = None
    date_to: date | None = None
    rating_focus: RatingFocus = Field(
        default="all", description="negative = complaints (1-3 stars), positive = praise (4-5 stars)"
    )
    reasoning: str = Field(description="One sentence on why this plan answers the question")


class Finding(BaseModel):
    statement: str = Field(description="A claim supported by the cited evidence. No numbers unless given in STATS.")
    evidence: list[str] = Field(min_length=1, description="Evidence labels such as E1, E4")
    confidence: Confidence


class RecommendedAction(BaseModel):
    title: str
    description: str
    department: str = Field(description="e.g. Product Engineering, Quality, Customer Support, Logistics")
    priority: Priority
    next_step: str = Field(description="The first concrete investigative or corrective step")
    evidence: list[str] = Field(min_length=1, description="Evidence labels supporting the action")


class AnalysisResult(BaseModel):
    summary: str = Field(description="2-4 sentence answer to the question, grounded in the findings")
    findings: list[Finding] = Field(default_factory=list)
    uncertainty: str = Field(description="What the evidence cannot establish, sample limits, alternative explanations")
    recommended_action: RecommendedAction | None = Field(
        default=None, description="Only when the evidence shows a problem worth acting on"
    )


class EvidenceItem(BaseModel):
    label: str
    review_id: str
    product_id: str
    product_name: str | None
    rating: float | None
    review_date: str
    excerpt: str
    relevance: float | None


class ScopeStats(BaseModel):
    """Deterministic numbers about the reviews in scope; the only numbers the LLM may quote."""

    reviews_in_scope: int
    products_in_scope: int
    date_first: str | None
    date_last: str | None
    rating_distribution: dict[str, int]
    negative_share: float | None = Field(description="Share of reviews rated 1-3 stars")
    average_rating: float | None
    signal: dict[str, Any] | None = Field(
        default=None,
        description="Statistics that triggered this investigation (alert or Launch Pulse test), passed through unchanged",
    )


class ApprovalDecision(BaseModel):
    decision: Literal["approve", "reject"]
    reviewer: str
    notes: str | None = None
