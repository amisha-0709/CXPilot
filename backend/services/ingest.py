"""One ingestion path for every source (CSV upload, connectors): load, embed, tag."""

from __future__ import annotations

from sqlalchemy import Engine, delete, func, select, update
from sqlalchemy.orm import Session

from backend.database.models import ReviewChunk, ReviewRecord
from backend.database.session import session_scope
from backend.ingestion.language_detection import is_hindi
from backend.services import review_store
from backend.services.topics import tag_reviews

BATCH = 200  # saved one by one: when a long import stops, only the last one is lost


def _analyse_batch(session: Session, workspace_id: str, embedder, tagger, translator, review_ids=None) -> tuple[int, int]:
    """Embed and tag up to BATCH waiting reviews. Both in the caller's one transaction: a review that is embedded but not
    tagged would count in every total, and its complaints would never be found."""
    ids = review_store.embed_batch(session, workspace_id, embedder, size=BATCH, translator=translator, review_ids=review_ids)
    return len(ids), tag_reviews(session, workspace_id, tagger, ids, embedder)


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
    # Everything that waits in the workspace, so also what an import that stopped halfway left behind.
    while True:
        with session_scope(engine) as s:
            n, found = _analyse_batch(s, workspace_id, embedder, tagger, translator)
        if not n:
            break
        embedded, mentions = embedded + n, mentions + found
    with session_scope(engine) as s:
        for i in range(0, len(ids), 5000):
            t, n = s.execute(
                select(func.count().filter(ReviewRecord.translated_by.is_not(None)), func.count().filter(~ReviewRecord.analysed))
                .where(ReviewRecord.workspace_id == workspace_id, ReviewRecord.review_id.in_(ids[i : i + 5000]))
            ).one()
            translated, not_analysed = translated + t, not_analysed + n
    return {"import_batch_id": import_batch_id, "inserted": inserted, "skipped_existing": skipped,
            "embedded": embedded, "topic_mentions": mentions, "translated": translated, "not_analysed": not_analysed}


def translate_stored(engine: Engine, workspace_id: str, *, embedder, tagger, translator) -> int:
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
    for i in range(0, len(ids), BATCH):
        batch = ids[i : i + BATCH]
        with session_scope(engine) as s:
            mine = lambda model: (model.workspace_id == workspace_id, model.review_id.in_(batch))  # noqa: E731
            s.execute(delete(ReviewChunk).where(*mine(ReviewChunk)))  # their topic mentions go with them
            s.execute(update(ReviewRecord).where(*mine(ReviewRecord)).values(embedded_at=None))
            _analyse_batch(s, workspace_id, embedder, tagger, translator, review_ids=batch)
            done += s.scalar(select(func.count()).where(*mine(ReviewRecord), ReviewRecord.translated_by.is_not(None))) or 0
    return done
