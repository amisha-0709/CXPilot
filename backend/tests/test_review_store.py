"""Database integration tests for loading, embedding and retrieval (synthetic data)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.intelligence.embeddings import HashingEmbedder
from backend.intelligence.reranking import KeywordOverlapReranker
from backend.services import review_store

EMB = HashingEmbedder()
NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


def product(pid, ws="ws_a", category="laptops"):
    return {
        "product_id": pid,
        "source": "test",
        "source_product_id": pid,
        "product_name": f"Laptop {pid}",
        "brand": "Acme",
        "product_category": category,
        "source_category_path": ["Electronics", "Laptops"],
        "product_model": None,
        "first_available_date": None,
        "source_average_rating": 4.0,
        "source_rating_count": 100,
        "source_review_records": 10,
        "workspace_id": ws,
    }


def review(rid, pid, text_, rating=2.0, ws="ws_a", month=1, language="en"):
    return {
        "review_id": rid,
        "source_review_id": rid,
        "review_text": text_,
        "review_text_clean": text_,
        "review_title": None,
        "rating": rating,
        "review_date": datetime(2022, month, 15, tzinfo=timezone.utc),
        "product_id": pid,
        "product_name": f"Laptop {pid}",
        "brand": "Acme",
        "product_category": "laptops",
        "product_model": None,
        "product_version": None,
        "country": None,
        "language": language,
        "language_confidence": 0.99,
        "source": "test",
        "verified_purchase": True,
        "helpful_votes": 0,
        "source_url": None,
        "reviewer_hash": "abc",
        "word_count": len(text_.split()),
        "quality_flags": [],
        "imported_at": NOW,
        "import_batch_id": "b1",
        "workspace_id": ws,
        "source_payload": '{"asin": "X"}',
    }


REVIEWS_A = [
    review("r1", "p1", "battery dies after three hours of use", 1.0, month=1),
    review("r2", "p1", "battery backup is terrible and drains fast", 2.0, month=2),
    review("r3", "p1", "great keyboard and bright display", 5.0, month=3),
    review("r4", "p2", "fan is loud and the laptop gets hot", 2.0, month=4),
    review("r5", "p2", "la bateria dura poco", 1.0, month=5, language="es"),
]


def load_a(session):
    return review_store.load_batch(
        session, workspace_id="ws_a", import_batch_id="b1", source="test", dataset_id=None,
        products=[product("p1"), product("p2")], reviews=REVIEWS_A,
    )


def test_load_is_idempotent_and_preserves_originals(db_session):
    batch = load_a(db_session)
    assert (batch.rows_inserted, batch.rows_skipped_existing, batch.status) == (5, 0, "completed")

    changed = [dict(REVIEWS_A[0], review_text="EDITED")]
    again = review_store.load_batch(
        db_session, workspace_id="ws_a", import_batch_id="b2", source="test", dataset_id=None,
        products=[product("p1")], reviews=changed,
    )
    assert (again.rows_inserted, again.rows_skipped_existing) == (0, 1)
    [stored] = review_store.get_reviews(db_session, "ws_a", ["r1"])
    assert stored.review_text == REVIEWS_A[0]["review_text"]  # original not overwritten
    assert stored.source_payload == {"asin": "X"}


def test_rejects_rows_for_another_workspace(db_session):
    with pytest.raises(ValueError):
        review_store.load_batch(
            db_session, workspace_id="ws_a", import_batch_id="bx", source="test", dataset_id=None,
            products=[product("p9", ws="ws_b")], reviews=[],
        )


def test_embed_and_search_with_filters(db_session):
    load_a(db_session)
    assert review_store.embed_missing(db_session, "ws_a", EMB) == 5
    assert review_store.embed_missing(db_session, "ws_a", EMB) == 0  # nothing left

    hits = review_store.search_reviews(db_session, "ws_a", "battery drains", EMB, k=3)
    assert hits[0].review_id in {"r1", "r2"}
    assert {h.review_id for h in hits[:2]} == {"r1", "r2"}
    assert all(h.similarity is not None for h in hits)

    # Structured filters narrow the evidence set.
    assert {h.review_id for h in review_store.search_reviews(db_session, "ws_a", "battery", EMB, product_ids=["p2"])} == {"r4"}
    assert {h.review_id for h in review_store.search_reviews(db_session, "ws_a", "battery", EMB, min_rating=4)} == {"r3"}
    assert "r5" not in {h.review_id for h in review_store.search_reviews(db_session, "ws_a", "bateria", EMB)}
    assert "r5" in {h.review_id for h in review_store.search_reviews(db_session, "ws_a", "bateria", EMB, analysed_only=False)}
    dated = review_store.search_reviews(
        db_session, "ws_a", "battery", EMB,
        date_from=datetime(2022, 2, 1, tzinfo=timezone.utc), date_to=datetime(2022, 4, 1, tzinfo=timezone.utc),
    )
    assert {h.review_id for h in dated} == {"r2", "r3"}


def test_workspaces_are_isolated(db_session):
    load_a(db_session)
    review_store.load_batch(
        db_session, workspace_id="ws_b", import_batch_id="b1", source="test", dataset_id=None,
        products=[product("p1", ws="ws_b")],
        reviews=[review("r1", "p1", "battery is excellent", 5.0, ws="ws_b")],
    )
    review_store.embed_missing(db_session, "ws_a", EMB)
    review_store.embed_missing(db_session, "ws_b", EMB)

    hits_b = review_store.search_reviews(db_session, "ws_b", "battery", EMB)
    assert [(h.review_id, h.rating) for h in hits_b] == [("r1", 5.0)]
    # Same review id in another workspace is a different record.
    [a] = review_store.get_reviews(db_session, "ws_a", ["r1"])
    [b] = review_store.get_reviews(db_session, "ws_b", ["r1"])
    assert a.review_text != b.review_text
    assert review_store.workspace_counts(db_session, "ws_b") == {"products": 1, "reviews": 1, "embedded": 1, "chunks": 1}


def test_search_returns_best_passage_of_long_review_once(db_session):
    long_text = (
        "I bought this for school and the keyboard feels great. "
        "The screen is bright and colours look accurate. "
        "Speakers are fine for video calls and the webcam is acceptable. "
        "Setup took ten minutes and updates installed without problems. "
        "Shipping was quick and the box was well packed. "
        "Overall the build feels solid for the price I paid here. "
        "However the battery drains completely in under two hours of browsing."
    )
    review_store.load_batch(
        db_session, workspace_id="ws_c", import_batch_id="b1", source="test", dataset_id=None,
        products=[product("p1", ws="ws_c")],
        reviews=[dict(review("r1", "p1", long_text, 3.0, ws="ws_c"), review_title="Good laptop overall")],
    )
    review_store.embed_missing(db_session, "ws_c", EMB)
    assert review_store.workspace_counts(db_session, "ws_c")["chunks"] >= 3

    [hit] = review_store.search_reviews(db_session, "ws_c", "battery drains", EMB, k=5)
    assert "battery drains" in hit.excerpt and hit.excerpt_kind == "body"
    start, end = hit.excerpt_span
    assert long_text[start:end] == hit.excerpt  # offsets point into the stored clean text


def test_keyword_side_ignores_terms_common_to_the_filtered_set(db_session):
    texts = [f"great laptop number {i} works well" for i in range(8)] + ["laptop overheats badly under load"]
    review_store.load_batch(
        db_session, workspace_id="ws_d", import_batch_id="b1", source="test", dataset_id=None,
        products=[product("p1", ws="ws_d")],
        reviews=[review(f"r{i}", "p1", t, ws="ws_d") for i, t in enumerate(texts)],
    )
    review_store.embed_missing(db_session, "ws_d", EMB)
    hits = review_store.search_reviews(db_session, "ws_d", "laptop overheats", EMB, k=3)
    assert hits[0].review_id == "r8" and hits[0].keyword_match
    # "laptop" is in every passage, so only "overheat" counts on the keyword side.
    assert [h.keyword_match for h in hits[1:]] == [False, False]


def test_reranker_reorders_candidates_and_reports_relevance(db_session):
    load_a(db_session)
    review_store.embed_missing(db_session, "ws_a", EMB)
    hits = review_store.search_reviews(
        db_session, "ws_a", "fan loud hot", EMB, k=2, reranker=KeywordOverlapReranker()
    )
    assert hits[0].review_id == "r4" and hits[0].relevance == 3.0
    assert len(hits) == 2 and all(h.relevance is not None for h in hits)
    plain = review_store.search_reviews(db_session, "ws_a", "fan loud hot", EMB, k=2)
    assert all(h.relevance is None for h in plain)
