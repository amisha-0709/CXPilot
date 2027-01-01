"""Loading reviews into Postgres and retrieving them as evidence.

Every function takes an explicit ``workspace_id`` and filters on it: there is no
code path that reads reviews across workspaces.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Sequence

from sqlalchemy import case, false, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.database.models import ImportBatch, ProductRecord, ReviewChunk, ReviewRecord, Workspace
from backend.ingestion.language_detection import is_hindi
from backend.intelligence.chunking import chunk_review
from backend.intelligence.embeddings import Embedder
from backend.intelligence.reranking import Reranker
from backend.intelligence.translation import Translator

PRODUCT_COLUMNS = {c.name for c in ProductRecord.__table__.columns} - {"created_at"}
REVIEW_COLUMNS = {c.name for c in ReviewRecord.__table__.columns} - {"embedded_at", "translated_by"}


def ensure_workspace(session: Session, workspace_id: str, name: str | None = None) -> None:
    session.execute(
        insert(Workspace)
        .values(workspace_id=workspace_id, name=name or workspace_id)
        .on_conflict_do_nothing(index_elements=["workspace_id"])
    )


def _chunks(rows: Sequence[dict], size: int) -> Iterable[Sequence[dict]]:
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def load_batch(
    session: Session,
    *,
    workspace_id: str,
    import_batch_id: str,
    source: str,
    dataset_id: str | None,
    products: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    summary: dict[str, Any] | None = None,
) -> ImportBatch:
    """Insert products and reviews. Existing rows are never overwritten (originals are preserved)."""
    ensure_workspace(session, workspace_id)
    batch = ImportBatch(
        workspace_id=workspace_id,
        import_batch_id=import_batch_id,
        source=source,
        dataset_id=dataset_id,
        status="running",
        rows_received=len(reviews),
        rows_inserted=0,
        rows_skipped_existing=0,
        summary=summary or {},
    )
    batch = session.merge(batch)  # merge returns the tracked copy; changes to the original are not saved
    session.flush()

    for p in products:
        if p["workspace_id"] != workspace_id:
            raise ValueError("product workspace_id does not match the import workspace")
    prod_rows = [{k: v for k, v in p.items() if k in PRODUCT_COLUMNS} | {"import_batch_id": import_batch_id} for p in products]
    for chunk in _chunks(prod_rows, 1000):
        session.execute(insert(ProductRecord).values(list(chunk)).on_conflict_do_nothing())

    inserted = 0
    for chunk in _chunks(reviews, 2000):
        rows = []
        for r in chunk:
            if r["workspace_id"] != workspace_id:
                raise ValueError("review workspace_id does not match the import workspace")
            row = {k: v for k, v in r.items() if k in REVIEW_COLUMNS}
            if isinstance(row.get("source_payload"), str):
                row["source_payload"] = json.loads(row["source_payload"])
            row["quality_flags"] = list(row.get("quality_flags") or [])
            rows.append(row)
        result = session.execute(
            insert(ReviewRecord).values(rows).on_conflict_do_nothing().returning(ReviewRecord.review_id)
        )
        inserted += len(result.fetchall())

    batch.rows_inserted = inserted
    batch.rows_skipped_existing = len(reviews) - inserted
    batch.status = "completed"
    batch.finished_at = datetime.now(timezone.utc)
    session.flush()
    return batch


def embed_batch(
    session: Session, workspace_id: str, embedder: Embedder, *, size: int = 500, translator: Translator | None = None,
    review_ids: Sequence[str] | None = None,
) -> list[str]:
    """Cut and embed up to ``size`` reviews that have not been embedded yet; returns their ids. With a ``translator``,
    Hindi passages are translated first and embedded in English; the stored passage keeps the customer's words."""
    query = (
        select(ReviewRecord.review_id, ReviewRecord.review_title, ReviewRecord.review_text_clean, ReviewRecord.language)
        .where(ReviewRecord.workspace_id == workspace_id, ReviewRecord.embedded_at.is_(None))
        .order_by(ReviewRecord.review_id)
        .limit(size)
    )
    if review_ids is not None:
        query = query.where(ReviewRecord.review_id.in_(list(review_ids)))
    rows = session.execute(query).all()
    if not rows:
        return []
    chunks = [(r.review_id, c) for r in rows for c in chunk_review(r.review_title, r.review_text_clean)]
    english: dict[tuple[str, int], str] = {}
    if translator:
        hindi_reviews = {r.review_id for r in rows if is_hindi(r.review_text_clean, r.language)}
        todo = [(rid, c) for rid, c in chunks if rid in hindi_reviews]
        for (rid, c), text_en in zip(todo, translator.translate([c.text for _, c in todo]) if todo else []):
            if text_en.strip():
                english[rid, c.chunk_index] = text_en.strip()
    vectors = embedder.embed([english.get((rid, c.chunk_index), c.text) for rid, c in chunks]) if chunks else []
    if chunks:
        session.execute(
            insert(ReviewChunk)
            .values(
                [
                    {
                        "workspace_id": workspace_id,
                        "review_id": rid,
                        "chunk_index": c.chunk_index,
                        "kind": c.kind,
                        "text": c.text,
                        "text_en": english.get((rid, c.chunk_index)),
                        "start_char": c.start_char,
                        "end_char": c.end_char,
                        "embedding": vec,
                        "embedding_model": embedder.model_name,
                    }
                    for (rid, c), vec in zip(chunks, vectors)
                ]
            )
            .on_conflict_do_nothing()
        )
    now = datetime.now(timezone.utc)
    translated = {rid for rid, _ in english}
    # ORM bulk UPDATE by primary key (workspace_id, review_id).
    session.execute(
        update(ReviewRecord),
        [{"workspace_id": workspace_id, "review_id": r.review_id, "embedded_at": now,
          "translated_by": translator.name if r.review_id in translated else None} for r in rows],
    )
    session.flush()
    return [r.review_id for r in rows]


def embed_missing(
    session: Session, workspace_id: str, embedder: Embedder, *, batch_size: int = 500, limit: int | None = None
) -> int:
    """Embed every review that has not been embedded yet, or up to ``limit``. It does not find topics: an import uses
    ``embed_batch`` and tags each batch in the same transaction. Returns the number of reviews processed."""
    done = 0
    while limit is None or done < limit:
        n = len(embed_batch(session, workspace_id, embedder, size=batch_size if limit is None else min(batch_size, limit - done)))
        if not n:
            break
        done += n
    return done


@dataclass(frozen=True)
class ReviewHit:
    review_id: str
    product_id: str
    product_name: str | None
    brand: str | None
    product_category: str | None
    rating: float | None
    review_date: datetime
    review_title: str | None
    excerpt: str
    excerpt_kind: str
    excerpt_span: tuple[int, int] | None
    review_text: str
    similarity: float  # cosine similarity of the excerpt to the query
    keyword_match: bool  # excerpt contains query terms (full-text search)
    score: float  # reciprocal-rank-fusion score from hybrid retrieval
    excerpt_en: str | None = None  # machine translation of a Hindi excerpt, for the reranker
    relevance: float | None = None  # cross-encoder score when a reranker is used (>0 = clear match)


RRF_K = 60  # standard reciprocal rank fusion constant
MAX_TERM_SHARE = 0.2  # keyword terms in more than 20% of filtered passages are ignored


def search_reviews(
    session: Session,
    workspace_id: str,
    query: str,
    embedder: Embedder,
    *,
    product_ids: Sequence[str] | None = None,
    product_category: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    max_rating: float | None = None,
    min_rating: float | None = None,
    analysed_only: bool = True,
    k: int = 20,
    reranker: Reranker | None = None,
) -> list[ReviewHit]:
    """Hybrid search over a workspace's review passages, with structured filters.

    Runs a vector search (meaning) and a Postgres full-text search (exact terms,
    OR-combined and stemmed), then merges both rankings with reciprocal rank
    fusion. Pure vector search confused e.g. "battery drains" with water-drain
    complaints; the keyword side anchors on the terms the user asked about.
    With a ``reranker``, up to 4*k hybrid candidates are re-scored by a
    cross-encoder and ordered by that relevance score.
    Returns at most one hit per review: its best-ranked passage.
    """
    want = k * 4 if reranker else k
    qvec = embedder.embed([query])[0]
    distance = ReviewChunk.embedding.cosine_distance(qvec).label("distance")
    pool = want * 5

    def base(*columns):
        stmt = (
            select(*columns)
            .select_from(ReviewChunk)
            .join(
                ReviewRecord,
                (ReviewRecord.workspace_id == ReviewChunk.workspace_id)
                & (ReviewRecord.review_id == ReviewChunk.review_id),
            )
            .where(ReviewChunk.workspace_id == workspace_id)
        )
        if product_ids:
            stmt = stmt.where(ReviewRecord.product_id.in_(list(product_ids)))
        if product_category:
            stmt = stmt.where(ReviewRecord.product_category == product_category)
        if date_from:
            stmt = stmt.where(ReviewRecord.review_date >= date_from)
        if date_to:
            stmt = stmt.where(ReviewRecord.review_date < date_to)
        if max_rating is not None:
            stmt = stmt.where(ReviewRecord.rating <= max_rating)
        if min_rating is not None:
            stmt = stmt.where(ReviewRecord.rating >= min_rating)
        if analysed_only:
            stmt = stmt.where(ReviewRecord.analysed)
        return stmt

    # Keyword side: weight each stemmed query term by its rarity (IDF) within the
    # filtered passages, so "battery" outweighs common words like "fast" or "laptop".
    lexemes = [
        lx
        for (lx,) in session.execute(
            select(func.unnest(func.tsvector_to_array(func.to_tsvector("english", query))))
        ).all()
    ]
    total = session.scalar(base(func.count())) or 0
    weighted: list[tuple[Any, float]] = []
    for lx in lexemes:
        match = ReviewChunk.text_tsv.op("@@")(func.to_tsquery("english", func.quote_literal(lx)))
        df = session.scalar(base(func.count()).where(match)) or 0
        # Skip terms that carry no information inside the filtered set
        # (e.g. "laptop" when searching the laptops category).
        if df and (df / total <= MAX_TERM_SHARE or len(lexemes) == 1):
            weighted.append((match, math.log(1 + total / df)))
    any_match = or_(*[m for m, _ in weighted]) if weighted else false()
    keyword_score = (
        sum((case((m, w), else_=0.0) for m, w in weighted), literal(0.0)) if weighted else literal(0.0)
    ).label("kw_score")

    # Filtered HNSW scans can return too few rows; let the index search further.
    session.execute(text("SET LOCAL hnsw.ef_search = 400"))
    vector_rows = session.execute(
        base(ReviewChunk, ReviewRecord, distance, keyword_score).order_by(distance).limit(pool)
    ).all()
    keyword_rows = (
        session.execute(
            base(ReviewChunk, ReviewRecord, distance, keyword_score)
            .where(any_match)
            .order_by(keyword_score.desc(), distance)
            .limit(pool)
        ).all()
        if weighted
        else []
    )

    fused: dict[tuple[str, int], dict] = {}
    for ranked in (vector_rows, keyword_rows):
        for position, (chunk, r, d, kw) in enumerate(ranked):
            key = (chunk.review_id, chunk.chunk_index)
            entry = fused.setdefault(key, {"chunk": chunk, "review": r, "distance": d, "kw": kw > 0, "score": 0.0})
            entry["score"] += 1.0 / (RRF_K + position + 1)

    hits: list[ReviewHit] = []
    seen: set[str] = set()
    for e in sorted(fused.values(), key=lambda e: (-e["score"], e["distance"])):
        chunk, r = e["chunk"], e["review"]
        if r.review_id in seen:
            continue
        seen.add(r.review_id)
        hits.append(
            ReviewHit(
                review_id=r.review_id,
                product_id=r.product_id,
                product_name=r.product_name,
                brand=r.brand,
                product_category=r.product_category,
                rating=r.rating,
                review_date=r.review_date,
                review_title=r.review_title,
                excerpt=chunk.text,
                excerpt_en=chunk.text_en,
                excerpt_kind=chunk.kind,
                excerpt_span=None if chunk.start_char is None else (chunk.start_char, chunk.end_char),
                review_text=r.review_text_clean,
                similarity=round(1 - float(e["distance"]), 4),
                keyword_match=e["kw"],
                score=round(e["score"], 5),
            )
        )
        if len(hits) == want:
            break
    if reranker and hits:
        scores = reranker.score(query, [h.excerpt_en or h.excerpt for h in hits])
        hits = [
            ReviewHit(**{**h.__dict__, "relevance": round(sc, 4)})
            for sc, h in sorted(zip(scores, hits), key=lambda x: -x[0])
        ]
    return hits[:k]


def get_reviews(session: Session, workspace_id: str, review_ids: Sequence[str]) -> list[ReviewRecord]:
    """Fetch reviews by id within a workspace; used to verify cited evidence."""
    if not review_ids:
        return []
    return list(
        session.scalars(
            select(ReviewRecord).where(
                ReviewRecord.workspace_id == workspace_id, ReviewRecord.review_id.in_(list(review_ids))
            )
        )
    )


def workspace_counts(session: Session, workspace_id: str) -> dict[str, int]:
    reviews = session.scalar(select(func.count()).where(ReviewRecord.workspace_id == workspace_id))
    embedded = session.scalar(
        select(func.count()).where(ReviewRecord.workspace_id == workspace_id, ReviewRecord.embedded_at.is_not(None))
    )
    chunks = session.scalar(select(func.count()).where(ReviewChunk.workspace_id == workspace_id))
    products = session.scalar(select(func.count()).where(ProductRecord.workspace_id == workspace_id))
    return {"products": products or 0, "reviews": reviews or 0, "embedded": embedded or 0, "chunks": chunks or 0}
