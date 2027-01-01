"""One ingestion path for every source (CSV upload, connectors): load, embed, tag."""

from __future__ import annotations

from sqlalchemy import Engine, delete, func, select, update

from backend.database.models import ReviewChunk, ReviewRecord
from backend.database.session import session_scope
from backend.ingestion.language_detection import is_hindi
from backend.services import review_store
from backend.services.topics import tag_reviews


def ingest_records(
    engine: Engine,
    workspace_id: str,
    *,
    import_batch_id: str,
    source: str,
    dataset_id: str | None,
    products: list[dict],
    reviews: list[dict],
    embedder,
    tagger,
    translator=None,
    summary: dict | None = None,
) -> dict:
    """Insert new records (existing ones are never overwritten), then embed and topic-tag them.
    With a ``translator`` Hindi reviews are translated for that. ``not_analysed`` counts the reviews of this import that are
    stored but that no topic, alert or investigation reads, because they are neither in English nor translated."""
    with session_scope(engine) as s:
        batch = review_store.load_batch(
            s, workspace_id=workspace_id, import_batch_id=import_batch_id, source=source, dataset_id=dataset_id,
            products=products, reviews=reviews, summary=summary or {},
        )
        inserted, skipped = batch.rows_inserted, batch.rows_skipped_existing
    embedded = mentions = translated = not_analysed = 0
    ids = list(dict.fromkeys(r["review_id"] for r in reviews))
    with session_scope(engine) as s:  # also after an import that stopped halfway: importing again finishes it
        embedded = review_store.embed_missing(s, workspace_id, embedder, translator=translator)
    if embedded:
        for i in range(0, len(ids), 5000):
            with session_scope(engine) as s:
                mentions += tag_reviews(s, workspace_id, tagger, ids[i : i + 5000], embedder)
    with session_scope(engine) as s:
        for i in range(0, len(ids), 5000):
            t, n = s.execute(
                select(func.count().filter(ReviewRecord.translated_by.is_not(None)), func.count().filter(~ReviewRecord.analysed))
                .where(ReviewRecord.workspace_id == workspace_id, ReviewRecord.review_id.in_(ids[i : i + 5000]))
            ).one()
            translated, not_analysed = translated + t, not_analysed + n
    return {"import_batch_id": import_batch_id, "inserted": inserted, "skipped_existing": skipped,
            "embedded": embedded, "topic_mentions": mentions, "translated": translated, "not_analysed": not_analysed}


def translate_stored(engine: Engine, workspace_id: str, *, embedder, tagger, translator, batch_size: int = 200) -> int:
    """Hindi reviews that were stored before translation was switched on: cut, translate, embed and tag them again.
    Each batch is saved as a whole, so it can be stopped and started again. Returns how many were translated."""
    with session_scope(engine) as s:
        rows = s.execute(
            select(ReviewRecord.review_id, ReviewRecord.review_text_clean, ReviewRecord.language)
            .where(ReviewRecord.workspace_id == workspace_id, ReviewRecord.translated_by.is_(None))
            .order_by(ReviewRecord.review_id)
        ).all()
    ids = [r.review_id for r in rows if is_hindi(r.review_text_clean, r.language)]
    done = 0
    for i in range(0, len(ids), batch_size):
        batch = ids[i : i + batch_size]
        with session_scope(engine) as s:
            mine = lambda model: (model.workspace_id == workspace_id, model.review_id.in_(batch))  # noqa: E731
            s.execute(delete(ReviewChunk).where(*mine(ReviewChunk)))  # their topic mentions go with them
            s.execute(update(ReviewRecord).where(*mine(ReviewRecord)).values(embedded_at=None))
            review_store.embed_missing(s, workspace_id, embedder, translator=translator)
            tag_reviews(s, workspace_id, tagger, batch, embedder)
            done += s.scalar(select(func.count()).where(*mine(ReviewRecord), ReviewRecord.translated_by.is_not(None))) or 0
    return done
