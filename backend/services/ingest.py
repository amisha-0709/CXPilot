"""One ingestion path for every source (CSV upload, connectors): load, embed, tag."""

from __future__ import annotations

from sqlalchemy import Engine

from backend.database.session import session_scope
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
    summary: dict | None = None,
) -> dict:
    """Insert new records (existing ones are never overwritten), then embed and topic-tag them."""
    with session_scope(engine) as s:
        batch = review_store.load_batch(
            s, workspace_id=workspace_id, import_batch_id=import_batch_id, source=source, dataset_id=dataset_id,
            products=products, reviews=reviews, summary=summary or {},
        )
        inserted, skipped = batch.rows_inserted, batch.rows_skipped_existing
    embedded = mentions = 0
    if inserted:
        with session_scope(engine) as s:
            embedded = review_store.embed_missing(s, workspace_id, embedder)
        ids = [r["review_id"] for r in reviews]
        for i in range(0, len(ids), 5000):
            with session_scope(engine) as s:
                mentions += tag_reviews(s, workspace_id, tagger, ids[i : i + 5000], embedder)
    return {"import_batch_id": import_batch_id, "inserted": inserted, "skipped_existing": skipped,
            "embedded": embedded, "topic_mentions": mentions}
