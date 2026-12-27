"""Deterministic statistics and catalogue lookups for an investigation scope."""

from __future__ import annotations

from datetime import datetime, time, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.agents.schemas import InvestigationScope, ScopeStats, WindowChange, WindowStats
from backend.database.models import ProductRecord, ReviewRecord


def scope_filters(workspace_id: str, scope: InvestigationScope, *, language: str | None = "en") -> list:
    conds = [ReviewRecord.workspace_id == workspace_id]
    if scope.product_ids:
        conds.append(ReviewRecord.product_id.in_(scope.product_ids))
    if scope.product_category:
        conds.append(ReviewRecord.product_category == scope.product_category)
    if scope.date_from:
        conds.append(ReviewRecord.review_date >= datetime.combine(scope.date_from, time.min, timezone.utc))
    if scope.date_to:
        conds.append(ReviewRecord.review_date < datetime.combine(scope.date_to, time.min, timezone.utc))
    if language:
        conds.append(ReviewRecord.language == language)
    return conds


def scope_stats(
    session: Session, workspace_id: str, scope: InvestigationScope, *, signal: dict | None = None
) -> ScopeStats:
    """Counts over all English reviews in scope (rating_focus does not narrow the statistics).

    With ``scope.baseline_from`` the same counts are computed for the window before
    the scope, together with the change between the two. ``signal`` is passed through."""
    current = _window_stats(session, workspace_id, scope)
    baseline = change = None
    if scope.baseline_from:
        window = scope.model_copy(update={"date_from": scope.baseline_from, "date_to": scope.date_from})
        baseline = _window_stats(session, workspace_id, window)
        change = _window_change(current, baseline, signal)
    return ScopeStats(**current.model_dump(), baseline=baseline, change=change, signal=signal)


def _window_change(current: WindowStats, baseline: WindowStats, signal: dict | None) -> WindowChange | None:
    """None when either window has no reviews: there is nothing to compare."""
    if not current.reviews_in_scope or not baseline.reviews_in_scope:
        return None

    def diff(a: float | None, b: float | None, scale: float, digits: int) -> float | None:
        return None if a is None or b is None else round((a - b) * scale, digits)

    signal = signal or {}
    return WindowChange(
        negative_share_points=diff(current.negative_share, baseline.negative_share, 100, 1),
        average_rating=diff(current.average_rating, baseline.average_rating, 1, 2),
        topic_share_points=diff(signal.get("recent_share"), signal.get("baseline_share"), 100, 1),
    )


def _window_stats(session: Session, workspace_id: str, scope: InvestigationScope) -> WindowStats:
    conds = scope_filters(workspace_id, scope)
    row = session.execute(
        select(
            func.count(),
            func.count(func.distinct(ReviewRecord.product_id)),
            func.min(ReviewRecord.review_date),
            func.max(ReviewRecord.review_date),
            func.avg(ReviewRecord.rating),
            func.count().filter(ReviewRecord.rating <= 3),
            func.count(ReviewRecord.rating),
        ).where(*conds)
    ).one()
    total, products, first, last, avg, negative, rated = row
    dist_rows = session.execute(
        select(ReviewRecord.rating, func.count()).where(*conds).group_by(ReviewRecord.rating)
    ).all()
    return WindowStats(
        reviews_in_scope=total,
        products_in_scope=products,
        date_first=first.date().isoformat() if first else None,
        date_last=last.date().isoformat() if last else None,
        rating_distribution={f"{int(r)}_star": n for r, n in sorted((r, n) for r, n in dist_rows if r is not None)},
        negative_share=round(negative / rated, 3) if rated else None,
        average_rating=round(float(avg), 2) if avg is not None else None,
    )


def product_catalogue(session: Session, workspace_id: str) -> list[dict]:
    rows = session.execute(
        select(
            ProductRecord.product_id,
            ProductRecord.product_name,
            ProductRecord.brand,
            ProductRecord.product_category,
        )
        .where(ProductRecord.workspace_id == workspace_id)
        .order_by(ProductRecord.product_category, ProductRecord.product_name)
    ).all()
    return [
        {"product_id": r.product_id, "name": (r.product_name or "")[:90], "brand": r.brand, "segment": r.product_category}
        for r in rows
    ]


def segments(session: Session, workspace_id: str) -> list[str]:
    return list(
        session.scalars(
            select(ProductRecord.product_category)
            .where(ProductRecord.workspace_id == workspace_id)
            .distinct()
            .order_by(ProductRecord.product_category)
        )
    )
