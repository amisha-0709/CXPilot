"""Hindi reviews: which ones are recognised, and what happens to them when they are translated."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from backend.database.models import ReviewChunk, ReviewRecord, TopicMention
from backend.database.session import session_scope
from backend.ingestion.language_detection import detect_languages, is_hindi
from backend.intelligence.embeddings import HashingEmbedder
from backend.intelligence.translation import MAX_WORDS, _pieces
from backend.services.ingest import ingest_records, translate_stored
from backend.services.topics import tag_workspace, topic_summary

HINDI = "Charger bilkul bekar hai, do din mein kharab ho gaya"
ENGLISH = "The sound is lovely and the colour looks great."
SPANISH = "Muy buena calidad del producto, estoy muy contento"


class Translator:
    name = "stand-in"

    def __init__(self, result="The battery died in two days."):
        self.result, self.seen = result, []

    def translate(self, texts):
        self.seen += texts
        return [self.result for _ in texts]


class Tagger:
    """Finds "battery", so only the translation can give a topic."""

    version, unit = "stand-in", "passage"

    def tag_passages(self, texts, X, embedder):
        return [[("battery", 0.9)] if "battery" in t.lower() else [] for t in texts]


def _ingest(engine, ws, texts, translator=None):
    languages = detect_languages(texts)
    base = {"workspace_id": ws, "product_id": "p1"}
    product = base | {"source": "test", "source_product_id": "p1", "product_name": "Phone", "product_category": "phones", "source_category_path": []}
    reviews = [
        base | {"review_id": f"r{i}", "source_review_id": f"r{i}", "review_text": t, "review_text_clean": t, "rating": 1.0,
                "review_date": datetime(2025, 1, 1 + i, tzinfo=timezone.utc), "product_category": "phones", "language": lang.language, "source": "test",
                "word_count": len(t.split()), "quality_flags": [], "imported_at": datetime.now(timezone.utc),
                "import_batch_id": "b", "source_payload": {}, "translated_by": "claimed by the file"}
        for i, (t, lang) in enumerate(zip(texts, languages))
    ]
    return ingest_records(engine, ws, import_batch_id="b", source="test", dataset_id=None, products=[product], reviews=reviews,
                          embedder=HashingEmbedder(), tagger=Tagger(), translator=translator)


def _state(engine, ws):
    with session_scope(engine) as s:
        chunks = s.execute(select(ReviewChunk.review_id, ReviewChunk.text, ReviewChunk.text_en).where(ReviewChunk.workspace_id == ws)
                           .order_by(ReviewChunk.review_id)).all()
        by = dict(s.execute(select(ReviewRecord.review_id, ReviewRecord.translated_by).where(ReviewRecord.workspace_id == ws)).all())
        mentions = set(s.scalars(select(TopicMention.review_id).where(TopicMention.workspace_id == ws)))
        topics = topic_summary(s, ws)
    return [tuple(c) for c in chunks], by, mentions, topics


@pytest.fixture
def ws():
    return f"tr_{uuid.uuid4().hex[:8]}"


@pytest.mark.parametrize("text", [
    HINDI, "Battery bhot jldi khtm hoti h, bekar", "sound acha nhi h", "बैटरी दो घंटे में खत्म हो जाती है",
    "Good product lekin delivery late thi", "kya bakwas product h", "display ki quality h",
])
def test_hindi_is_recognised_in_both_scripts_and_in_chat_spelling(text):
    assert is_hindi(text, detect_languages([text])[0].language)


@pytest.mark.parametrize("text", [
    ENGLISH, SPANISH, "Does not fit single DIN", "Case for iPhone SE broke", "Drove a 7000 mile trip with it", "jouet ne correspond pas à un H 107", "ne tient pas 2 h",
    "Mein Akku ist nach drei Tagen kaputt", "Hai ragione, ottimo prodotto e arrivato in tempo", "Ce produit ne marche plus", "",
])
def test_other_languages_are_never_taken_for_hindi(text):
    assert not is_hindi(text, detect_languages([text])[0].language)


def test_only_hindi_is_translated_and_the_customers_words_stay(db_engine, ws):
    tr = Translator()
    res = _ingest(db_engine, ws, [HINDI, ENGLISH, SPANISH], tr)
    assert (res["translated"], res["not_analysed"], res["topic_mentions"]) == (1, 1, 1)
    assert tr.seen == [HINDI]
    chunks, by, mentions, topics = _state(db_engine, ws)
    assert chunks == [("r0", HINDI, tr.result), ("r1", ENGLISH, None), ("r2", SPANISH, None)]
    assert by == {"r0": "stand-in", "r1": None, "r2": None}  # never what the import claims
    # Counted in the complaint and in the total: a rate over English reviews only would be too high.
    assert [(t.topic, t.reviews, t.total_reviews) for t in topics] == [("battery", 1, 2)]
    tag_workspace(db_engine, ws, Tagger())
    assert _state(db_engine, ws)[2] == {"r0"}  # tagging again reads the translation too


def test_an_empty_translation_does_not_count_as_analysed(db_engine, ws):
    res = _ingest(db_engine, ws, [HINDI], Translator(" "))
    assert (res["translated"], res["not_analysed"]) == (0, 1)


def test_reviews_stored_before_can_be_translated_later(db_engine, ws):
    other = ws + "_other"
    for w in (ws, other):
        assert _ingest(db_engine, w, [HINDI, ENGLISH, SPANISH])["not_analysed"] == 2
    kw = dict(embedder=HashingEmbedder(), tagger=Tagger())
    assert translate_stored(db_engine, ws, translator=Translator(), **kw) == 1
    chunks, by, mentions, _ = _state(db_engine, ws)
    assert mentions == {"r0"} and by["r0"] == "stand-in" and len(chunks) == 3
    assert translate_stored(db_engine, ws, translator=Translator(), **kw) == 0  # nothing left to do
    assert _state(db_engine, other)[1:3] == ({"r0": None, "r1": None, "r2": None}, set())


def test_importing_again_finishes_an_import_that_stopped_while_translating(db_engine, ws):
    class Broken(Translator):
        def translate(self, texts):
            raise RuntimeError("out of memory")

    with pytest.raises(RuntimeError):
        _ingest(db_engine, ws, [HINDI, ENGLISH], Broken())
    res = _ingest(db_engine, ws, [HINDI, ENGLISH], Translator())
    assert (res["inserted"], res["translated"], res["topic_mentions"]) == (0, 1, 1)


def test_long_text_is_translated_in_pieces_without_losing_a_word():
    words = [f"w{i}" for i in range(100)]
    pieces = _pieces(" ".join(words) + ". Ek aur. खराब है। बेकार है।")
    assert " ".join(pieces[:3]).rstrip(".").split() == words and all(len(p.split()) <= MAX_WORDS for p in pieces)
    assert pieces[3:] == ["Ek aur.", "खराब है।", "बेकार है।"]


def test_a_missing_model_stops_the_import_before_anything_is_stored(db_engine, ws):
    from fastapi.testclient import TestClient

    from backend.api.main import app
    from backend.api.services import Services

    def missing():
        raise OSError("no such model")

    stand_in = lambda: None  # noqa: E731
    app.state.services = Services(db_engine, "", HashingEmbedder, stand_in, stand_in, stand_in, Tagger, missing)
    try:
        with TestClient(app) as client:
            r = client.post(f"/workspaces/{ws}/imports/csv", files={"file": ("a.csv", f'id,product,date,review\n1,Phone,2025-01-01,"{HINDI}"\n')})
            assert r.status_code == 503 and "Nothing was imported" in r.json()["detail"]
            assert client.get(f"/workspaces/{ws}/overview").status_code == 404
    finally:
        del app.state.services
