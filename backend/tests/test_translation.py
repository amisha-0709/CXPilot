"""Hindi reviews: which ones are recognised, and what happens to them when they are translated."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from backend.database.models import ReviewChunk, ReviewRecord, TopicMention
from backend.database.session import session_scope
from backend.ingestion.language_detection import detect_languages, is_hindi
from backend.intelligence.embeddings import HashingEmbedder
from backend.intelligence.reranking import KeywordOverlapReranker
from backend.intelligence.translation import MAX_WORDS, _pieces
from backend.services.ingest import ingest_records, translate_stored
from backend.services.review_store import search_reviews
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


def _ingest(engine, ws, texts, translator=None, tagger=None, prefix="r"):
    languages = detect_languages(texts)
    base = {"workspace_id": ws, "product_id": "p1"}
    product = base | {"source": "test", "source_product_id": "p1", "product_name": "Phone", "product_category": "phones", "source_category_path": []}
    reviews = [
        base | {"review_id": f"{prefix}{i}", "source_review_id": f"{prefix}{i}", "review_text": t, "review_text_clean": t, "rating": 1.0,
                "review_date": datetime(2025, 1, 1 + i, tzinfo=timezone.utc), "product_category": "phones", "language": lang.language, "source": "test",
                "word_count": len(t.split()), "quality_flags": [], "imported_at": datetime.now(timezone.utc),
                "import_batch_id": "b", "source_payload": {}, "translated_by": "claimed by the file"}
        for i, (t, lang) in enumerate(zip(texts, languages))
    ]
    return ingest_records(engine, ws, import_batch_id="b", source="test", dataset_id=None, products=[product], reviews=reviews,
                          embedder=HashingEmbedder(), tagger=tagger or Tagger(), translator=translator)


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
    "My Mila air purifier is loud", "Tera barcode scanner stopped working", "Great grinder for garam masala",
    "The toy train does not toot", "Shipped from Hai Phong and broken", "Costa due mila euro e non funziona",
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


class BrokenTranslator(Translator):
    def translate(self, texts):
        raise RuntimeError("out of memory")


class BrokenTagger(Tagger):
    def tag_passages(self, texts, X, embedder):
        raise RuntimeError("out of memory")


@pytest.mark.parametrize("broken", [{"translator": BrokenTranslator()}, {"translator": Translator(), "tagger": BrokenTagger()}])
@pytest.mark.parametrize("next_step", ["same file", "another file", "translate_stored"])
def test_an_import_that_stopped_halfway_never_loses_a_complaint(db_engine, ws, broken, next_step):
    texts = [HINDI, "The battery is dead.", ENGLISH]
    with pytest.raises(RuntimeError):
        _ingest(db_engine, ws, texts, **broken)
    if next_step == "translate_stored":
        translate_stored(db_engine, ws, embedder=HashingEmbedder(), tagger=Tagger(), translator=Translator())
    if next_step == "another file":
        _ingest(db_engine, ws, ["Nice colour and a good sound."], Translator(), prefix="other")
    else:
        assert _ingest(db_engine, ws, texts, Translator())["inserted"] == 0
    assert _state(db_engine, ws)[2] == {"r0", "r1"}


def test_a_long_import_keeps_what_was_done_before_it_stopped(db_engine, ws, monkeypatch):
    monkeypatch.setattr("backend.services.ingest.BATCH", 1)
    with pytest.raises(RuntimeError):
        _ingest(db_engine, ws, ["The battery is dead.", HINDI], BrokenTranslator())
    assert _state(db_engine, ws)[2] == {"r0"}


def test_alerts_launch_reports_and_investigations_count_translated_reviews(db_engine, ws):
    from backend.agents.schemas import InvestigationScope
    from backend.services.alerts import AlertRules, window_counts as alert_counts
    from backend.services.launch_pulse import launch_candidates, launch_dates, window_counts as launch_counts
    from backend.services.scope import scope_stats

    _ingest(db_engine, ws, [HINDI, ENGLISH, SPANISH], Translator())
    with session_scope(db_engine) as s:
        pair = next(p for p in alert_counts(s, ws, date(2025, 2, 1), AlertRules()) if (p.scope_type, p.topic) == ("product", "battery"))
        assert (pair.recent_mentions, pair.recent_reviews) == (1, 2)
        launch = launch_counts(s, ws, "p1", date(2025, 1, 1), date(2025, 2, 1))
        assert (launch.topics, launch.reviews) == ({"battery": 1}, 2)
        assert launch_dates(s, ws)["p1"][0] == date(2025, 1, 1)  # the Hindi review is the first one
        assert launch_candidates(s, ws)[0]["early_reviews"] == 2
        assert scope_stats(s, ws, InvestigationScope()).reviews_in_scope == 2


def test_search_ranks_by_the_translation_and_returns_the_original(db_engine, ws):
    _ingest(db_engine, ws, [HINDI, ENGLISH], Translator())
    with session_scope(db_engine) as s:
        hit = search_reviews(s, ws, "battery died", HashingEmbedder(), reranker=KeywordOverlapReranker())[0]
    assert hit.excerpt == HINDI and hit.relevance == 2  # "battery" and "died" are only in the translation


def test_an_investigation_quotes_the_customers_words(db_engine, ws):
    from backend.agents.investigation import postgres_checkpointer, start_investigation
    from backend.tests.test_investigation_graph import ANALYSIS, BATTERY_PLAN, FakeAnalyst, FakePlanner, deps

    _ingest(db_engine, ws, [HINDI, ENGLISH], Translator("The battery drains quickly and dies."))
    plan = BATTERY_PLAN.model_copy(update={"product_ids": [], "product_category": None})
    with postgres_checkpointer(db_engine.url.render_as_string(hide_password=False)) as saver:
        out = start_investigation(deps(db_engine, FakePlanner(plan), FakeAnalyst(ANALYSIS)), saver, workspace_id=ws, question="Battery?")
    assert [(e["excerpt"], e["translated"]) for e in out.state["evidence"]] == [(HINDI, True)]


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
        raise MemoryError

    stand_in = lambda: None  # noqa: E731
    app.state.services = Services(db_engine, "", HashingEmbedder, stand_in, stand_in, stand_in, Tagger, missing)
    try:
        with TestClient(app) as client:
            r = client.post(f"/workspaces/{ws}/imports/csv", files={"file": ("a.csv", f'id,product,date,review\n1,Phone,2025-01-01,"{HINDI}"\n')})
            assert r.status_code == 503 and "Nothing was imported" in r.json()["detail"]
            assert client.get(f"/workspaces/{ws}/overview").status_code == 404
    finally:
        del app.state.services
