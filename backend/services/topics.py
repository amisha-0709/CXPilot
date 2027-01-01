"""Complaint-topic tagging of stored passages, topic summaries and monthly trends.

Rates are per review: a review counts once for a topic however many of its
passages mention it. Denominators are all analysed reviews in the scope, so a
rate reads "share of reviews that complain about <topic>". Analysed means in English,
or translated into it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Callable

import numpy as np
from sqlalchemy import Engine, and_, delete, func, insert, select
from sqlalchemy.orm import Session

from backend.database.models import ReviewChunk, ReviewRecord, TopicMention
from backend.database.session import session_scope
from backend.intelligence.topic_tagger import TopicTagger

# What the models read: the translation of a Hindi passage, else the passage itself.
_READ = func.coalesce(ReviewChunk.text_en, ReviewChunk.text).label("text")


def tag_workspace(
    engine: Engine,
    workspace_id: str,
    tagger: TopicTagger,
    *,
    batch_size: int = 20_000,
    progress: Callable[[int, int], None] | None = None,
    embedder=None,
) -> dict[str, int]:
    """(Re)tag every analysed passage in the workspace. Previous mentions are replaced, so the
    stored tags always come from one tagger version."""
    with session_scope(engine) as s:
        s.execute(delete(TopicMention).where(TopicMention.workspace_id == workspace_id))
        total = s.scalar(
            select(func.count())
            .select_from(ReviewChunk)
            .join(ReviewRecord, and_(ReviewRecord.workspace_id == ReviewChunk.workspace_id, ReviewRecord.review_id == ReviewChunk.review_id))
            .where(ReviewChunk.workspace_id == workspace_id, ReviewRecord.analysed)
        )
    passages = mentions = 0
    last_key: tuple[str, int] = ("", -1)
    while True:
        with session_scope(engine) as s:
            rows = s.execute(
                select(ReviewChunk.review_id, ReviewChunk.chunk_index, _READ, ReviewChunk.embedding)
                .join(ReviewRecord, and_(ReviewRecord.workspace_id == ReviewChunk.workspace_id, ReviewRecord.review_id == ReviewChunk.review_id))
                .where(
                    ReviewChunk.workspace_id == workspace_id,
                    ReviewRecord.analysed,
                    # keyset pagination over the primary key
                    (ReviewChunk.review_id > last_key[0])
                    | ((ReviewChunk.review_id == last_key[0]) & (ReviewChunk.chunk_index > last_key[1])),
                )
                .order_by(ReviewChunk.review_id, ReviewChunk.chunk_index)
                .limit(batch_size)
            ).all()
            if not rows:
                break
            tags = _tag_rows(tagger, rows, embedder)
            values = [
                {
                    "workspace_id": workspace_id,
                    "review_id": r.review_id,
                    "chunk_index": r.chunk_index,
                    "topic": topic,
                    "score": round(score, 4),
                    "tagger_version": tagger.version,
                }
                for r, row_tags in zip(rows, tags)
                for topic, score in row_tags
            ]
            if values:
                s.execute(insert(TopicMention), values)
            passages += len(rows)
            mentions += len(values)
            last_key = (rows[-1].review_id, rows[-1].chunk_index)
        if progress:
            progress(passages, total or 0)
    return {"passages": passages, "mentions": mentions}


def _review_filters(
    workspace_id: str,
    *,
    product_ids: list[str] | None = None,
    category: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list:
    conds = [ReviewRecord.workspace_id == workspace_id, ReviewRecord.analysed]
    if product_ids:
        conds.append(ReviewRecord.product_id.in_(product_ids))
    if category:
        conds.append(ReviewRecord.product_category == category)
    if date_from:
        conds.append(ReviewRecord.review_date >= datetime.combine(date_from, time.min, timezone.utc))
    if date_to:
        conds.append(ReviewRecord.review_date < datetime.combine(date_to, time.min, timezone.utc))
    return conds


def _mentioned_reviews(workspace_id: str, topic: str | None = None):
    """Distinct (review_id, topic) pairs with at least one tagged passage."""
    q = select(TopicMention.review_id, TopicMention.topic).where(TopicMention.workspace_id == workspace_id)
    if topic:
        q = q.where(TopicMention.topic == topic)
    return q.distinct().subquery()


@dataclass(frozen=True)
class TopicCount:
    topic: str
    reviews: int  # reviews mentioning the topic
    total_reviews: int  # all analysed reviews in scope

    @property
    def rate(self) -> float:
        return self.reviews / self.total_reviews if self.total_reviews else 0.0


def topic_summary(session: Session, workspace_id: str, **scope) -> list[TopicCount]:
    """Reviews complaining about each topic in the scope, most frequent first."""
    conds = _review_filters(workspace_id, **scope)
    total = session.scalar(select(func.count()).select_from(ReviewRecord).where(*conds)) or 0
    m = _mentioned_reviews(workspace_id)
    rows = session.execute(
        select(m.c.topic, func.count())
        .select_from(m)
        .join(ReviewRecord, and_(ReviewRecord.workspace_id == workspace_id, ReviewRecord.review_id == m.c.review_id))
        .where(*conds)
        .group_by(m.c.topic)
        .order_by(func.count().desc())
    ).all()
    return [TopicCount(topic, n, total) for topic, n in rows]


@dataclass(frozen=True)
class TrendPoint:
    month: date
    reviews: int
    mentions: int  # reviews mentioning the topic

    @property
    def rate(self) -> float | None:
        return self.mentions / self.reviews if self.reviews else None


def monthly_trend(session: Session, workspace_id: str, topic: str, **scope) -> list[TrendPoint]:
    """Monthly review counts and topic-mention counts. Months with no reviews are included
    (reviews=0) so gaps are visible rather than silently skipped."""
    conds = _review_filters(workspace_id, **scope)
    month = func.date_trunc("month", ReviewRecord.review_date).label("month")
    m = _mentioned_reviews(workspace_id, topic)
    rows = session.execute(
        select(month, func.count(), func.count(m.c.review_id))
        .select_from(ReviewRecord)
        .outerjoin(m, m.c.review_id == ReviewRecord.review_id)
        .where(*conds)
        .group_by(month)
        .order_by(month)
    ).all()
    if not rows:
        return []
    by_month = {r[0].date(): (r[1], r[2]) for r in rows}
    out, cur, last = [], rows[0][0].date(), rows[-1][0].date()
    while cur <= last:
        n, k = by_month.get(cur, (0, 0))
        out.append(TrendPoint(cur, n, k))
        cur = date(cur.year + (cur.month == 12), cur.month % 12 + 1, 1)
    return out


def _tag_rows(tagger: TopicTagger, rows, embedder) -> list[list[tuple[str, float]]]:
    if tagger.unit == "sentence" and embedder is None:
        from backend.intelligence.embeddings import get_embedder

        embedder = get_embedder()
    X = np.stack([np.asarray(r.embedding, dtype=np.float32) for r in rows])
    return tagger.tag_passages([r.text for r in rows], X, embedder)


def tag_reviews(
    session: Session, workspace_id: str, tagger: TopicTagger, review_ids: list[str], embedder=None
) -> int:
    """Tag the passages of specific reviews (e.g. a new import). Replaces their previous tags.
    Returns the number of mentions stored."""
    if not review_ids:
        return 0
    session.execute(
        delete(TopicMention).where(TopicMention.workspace_id == workspace_id, TopicMention.review_id.in_(review_ids))
    )
    rows = session.execute(
        select(ReviewChunk.review_id, ReviewChunk.chunk_index, _READ, ReviewChunk.embedding)
        .join(ReviewRecord, and_(ReviewRecord.workspace_id == ReviewChunk.workspace_id, ReviewRecord.review_id == ReviewChunk.review_id))
        .where(ReviewChunk.workspace_id == workspace_id, ReviewChunk.review_id.in_(review_ids), ReviewRecord.analysed)
    ).all()
    if not rows:
        return 0
    tags = _tag_rows(tagger, rows, embedder)
    values = [
        {"workspace_id": workspace_id, "review_id": r.review_id, "chunk_index": r.chunk_index, "topic": t,
         "score": round(sc, 4), "tagger_version": tagger.version}
        for r, row_tags in zip(rows, tags)
        for t, sc in row_tags
    ]
    if values:
        session.execute(insert(TopicMention), values)
    return len(values)
