"""Topic tagging, trends and emerging-issue alerts.

Uses the hashing embedder and a hand-built linear tagger whose "noise" head fires
on passages containing the word "loud", so expected tags are known exactly.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import numpy as np
import pytest

from backend.database.models import Alert, TopicMention
from backend.database.session import session_scope
from backend.intelligence.aspects import TOPIC_KEYS, TOPICS
from backend.intelligence.embeddings import HashingEmbedder
from backend.intelligence.topic_tagger import EncoderScorer, LinearScorer, PrototypeScorer, TopicTagger, load_tagger
from backend.services import review_store
from backend.services.alerts import (
    AlertRules,
    PairCounts,
    add_months,
    benjamini_hochberg,
    evaluate_pairs,
    fisher_greater,
    investigation_request,
    investigation_signal,
    list_alerts,
    run_alerts,
    set_status,
)
from backend.services.scope import scope_stats
from backend.services.topics import monthly_trend, tag_workspace, topic_summary
from backend.tests.test_review_store import product, review

NOISE = TOPIC_KEYS.index("noise")


def loud_tagger() -> TopicTagger:
    emb = HashingEmbedder()
    W = np.zeros((len(TOPICS), emb.dim), dtype=np.float32)
    W[NOISE] = 50 * np.asarray(emb.embed(["loud"])[0])
    b = np.full(len(TOPICS), -20.0, dtype=np.float32)
    b[NOISE] = -1.0
    thresholds = np.full(len(TOPICS), np.inf, dtype=np.float32)
    thresholds[NOISE] = 0.5
    return TopicTagger(LinearScorer(W, b), thresholds, version="test-loud")


# ------------------------------------------------------------------ pure logic


def test_taxonomy_keys_unique_and_seeded():
    assert len(set(TOPIC_KEYS)) == len(TOPIC_KEYS)
    assert all(t.complaint_seeds for t in TOPICS)


def test_linear_tagger_tags_exactly_matching_passages():
    tagger = loud_tagger()
    X = np.asarray(HashingEmbedder().embed(["the fan is so loud", "quiet and great", "battery is fine"]))
    tags = tagger.tag(X)
    assert [t[0][0] if t else None for t in tags] == ["noise", None, None]


def test_tagger_save_load_roundtrip_keeps_untaggable_topics(tmp_path):
    tagger = loud_tagger()
    path = tmp_path / "model.json"
    tagger.save(path, metrics={"micro": {"f1": 0.5}})
    assert '"thresholds"' in path.read_text() and "Infinity" not in path.read_text()
    loaded = load_tagger(path)
    assert loaded.version == "test-loud"
    assert np.isinf(loaded.thresholds[0]) and loaded.thresholds[NOISE] == pytest.approx(0.5)
    X = np.asarray(HashingEmbedder().embed(["so loud", "nice"]))
    assert loaded.tag(X) == tagger.tag(X)


def sentence_tagger() -> TopicTagger:
    """Noise when a sentence says "loud", gated by the sentence also saying "too"."""
    t = loud_tagger()
    g = 50 * np.asarray(HashingEmbedder().embed(["too"]))
    return TopicTagger(t.scorer, t.thresholds, "test-sentence", gate=LinearScorer(g, np.array([-1.0])),
                       gate_threshold=0.5, unit="sentence")


class CountingEmbedder(HashingEmbedder):
    def __init__(self):
        super().__init__()
        self.texts: list[str] = []

    def embed(self, texts):
        self.texts += list(texts)
        return super().embed(texts)


def test_sentence_tagger_scores_each_sentence_and_gates_praise():
    emb = CountingEmbedder()
    texts = ["Not loud at all. Battery is great.", "Great sound. It is too loud.", "Way too loud"]
    X = np.asarray(HashingEmbedder().embed(texts))
    assert [bool(t) for t in loud_tagger().tag(X)] == [True, True, True]  # passage tagger: "loud" anywhere
    tags = sentence_tagger().tag_passages(texts, X, emb)
    assert [[k for k, _ in t] for t in tags] == [[], ["noise"], ["noise"]]
    # single-sentence passages reuse their stored embedding; only multi-sentence ones are embedded
    assert emb.texts == ["Not loud at all.", "Battery is great.", "Great sound.", "It is too loud."]
    with pytest.raises(ValueError):
        sentence_tagger().tag_passages(texts[:1], X[:1], None)
    assert sentence_tagger().tag_passages(texts[2:], X[2:], None)[0][0][0] == "noise"


def test_sentence_tagger_roundtrip_keeps_gate_and_unit(tmp_path):
    t = sentence_tagger()
    t.save(tmp_path / "m.json")
    loaded = load_tagger(tmp_path / "m.json")
    assert loaded.unit == "sentence" and loaded.gate is not None
    texts = ["Not loud at all. Fine.", "It is too loud. Sad."]
    X = np.asarray(HashingEmbedder().embed(texts))
    assert loaded.tag_passages(texts, X, HashingEmbedder()) == t.tag_passages(texts, X, HashingEmbedder())


class FakeEncoder(EncoderScorer):
    """EncoderScorer with the transformer replaced by the hashing embedder (no download)."""

    def pooled(self, texts):
        self.seen = getattr(self, "seen", []) + list(texts)
        return np.asarray(HashingEmbedder().embed(texts), dtype=np.float32)


def encoder_tagger() -> TopicTagger:
    t = loud_tagger()
    return TopicTagger(FakeEncoder("org/encoder", t.scorer.W, t.scorer.b, revision="abc123"), t.thresholds,
                       "test-encoder", unit="sentence")


def test_encoder_tagger_reads_sentences_not_stored_embeddings(tmp_path):
    t = encoder_tagger()
    texts = ["Great sound. It is so loud.", "Quiet and great", ""]
    tags = t.tag_passages(texts, None)
    assert [[k for k, _ in x] for x in tags] == [["noise"], [], []]
    assert t.scorer.seen == ["Great sound.", "It is so loud.", "Quiet and great"]
    t.save(tmp_path / "m.json")
    data = __import__("json").loads((tmp_path / "m.json").read_text())
    assert data["encoder"] == {"repo": "org/encoder", "revision": "abc123", "max_length": 96, "pooling": "mean"}
    loaded = load_tagger(tmp_path / "m.json")
    assert isinstance(loaded.scorer, EncoderScorer) and loaded.scorer.revision == "abc123"
    np.testing.assert_allclose(loaded.scorer.W, t.scorer.W, atol=1e-5)


def test_split_sentences():
    from backend.intelligence.sentences import MAX_CHARS, split_sentences

    assert split_sentences("Easy to pair. The left one drops out!") == ["Easy to pair.", "The left one drops out!"]
    assert split_sentences("Great!!Battery died\nApp v2.1 crashes") == ["Great!!", "Battery died", "App v2.1 crashes"]
    assert split_sentences("") == [] and split_sentences("ok") == ["ok"]
    assert all(len(x) <= MAX_CHARS for x in split_sentences("word " * 300))


def test_prototype_scorer_prefers_complaint_over_praise():
    scorer = PrototypeScorer(HashingEmbedder())
    S = scorer.scores(np.asarray(HashingEmbedder().embed(["battery drains very fast", "great battery life"])))
    battery = TOPIC_KEYS.index("battery")
    assert S[0, battery] > S[1, battery]


def test_benjamini_hochberg_matches_reference():
    # Reference values computed with statsmodels.multipletests(method="fdr_bh").
    p = [0.01, 0.04, 0.03, 0.005, 0.5]
    assert benjamini_hochberg(p) == pytest.approx([0.025, 0.05, 0.05, 0.025, 0.5])


def test_add_months_and_fisher_direction():
    assert add_months(date(2022, 1, 1), -3) == date(2021, 10, 1)
    assert add_months(date(2022, 11, 1), 2) == date(2023, 1, 1)
    assert fisher_greater(20, 100, 10, 400) < 0.001  # 20% vs 2.5%
    assert fisher_greater(2, 100, 40, 400) > 0.9  # a fall is never an alert


def test_rules_require_data_effect_size_and_mentions():
    rules = AlertRules(min_recent_reviews=50, min_baseline_reviews=100, min_recent_mentions=5, min_rate_ratio=1.5)
    pairs = [
        PairCounts("product", "rising", "noise", 100, 20, 400, 10),
        PairCounts("product", "thin", "noise", 30, 15, 400, 10),  # too few recent reviews
        PairCounts("product", "tiny", "noise", 1000, 4, 4000, 0),  # significant-ish, too few mentions
        PairCounts("product", "flat", "noise", 100, 5, 400, 20),
    ]
    tested, alerting, insufficient = evaluate_pairs(pairs, rules)
    assert {p.scope_id for p in tested} == {"rising", "tiny", "flat"}
    assert insufficient == 1
    assert [p.scope_id for p in alerting] == ["rising"]


# ------------------------------------------------------------------ database


def _review(rid: str, pid: str, text: str, when: date, ws: str, category: str = "laptops") -> dict:
    r = review(rid, pid, text, ws=ws)
    r["review_date"] = datetime(when.year, when.month, 10, tzinfo=timezone.utc)
    r["product_category"] = category
    return r


@pytest.fixture(scope="module")
def noisy_workspace(db_engine):
    """p1: ~5% 'loud' reviews through 2021, then 40% in Jan-Mar 2022. p2: steady."""
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    rows, n = [], 0
    month = date(2021, 1, 1)
    while month < date(2022, 4, 1):
        recent = month >= date(2022, 1, 1)
        for pid in ("p1", "p2"):
            for i in range(20):
                loud = (pid == "p1" and recent and i < 8) or i == 0 and month.month % 2 == 0
                text = "it is loud and annoying" if loud else "works fine and looks nice"
                rows.append(_review(f"r{n}", pid, text, month, ws))
                n += 1
        month = add_months(month, 1)
    with session_scope(db_engine) as s:
        review_store.load_batch(
            s, workspace_id=ws, import_batch_id="b1", source="test", dataset_id=None,
            products=[product("p1", ws=ws), product("p2", ws=ws)], reviews=rows,
        )
        review_store.embed_missing(s, ws, HashingEmbedder())
    result = tag_workspace(db_engine, ws, loud_tagger(), batch_size=97)
    return ws, result


def test_tagging_covers_every_passage_and_is_idempotent(db_engine, noisy_workspace):
    ws, first = noisy_workspace
    assert first["passages"] == 15 * 2 * 20
    again = tag_workspace(db_engine, ws, loud_tagger(), batch_size=1000)
    assert again == first  # retagging replaces rather than duplicates
    with session_scope(db_engine) as s:
        assert s.query(TopicMention).filter_by(workspace_id=ws).count() == first["mentions"]


def test_summary_and_trend_counts(db_engine, noisy_workspace):
    ws, _ = noisy_workspace
    with session_scope(db_engine) as s:
        summary = topic_summary(s, ws, product_ids=["p1"], date_from=date(2022, 1, 1))
        assert [(c.topic, c.reviews, c.total_reviews) for c in summary] == [("noise", 24, 60)]
        trend = monthly_trend(s, ws, "noise", product_ids=["p1"])
    assert len(trend) == 15 and all(p.reviews == 20 for p in trend)
    assert trend[0].mentions == 0 and trend[1].mentions == 1  # Feb 2021: one loud review
    assert trend[-1].mentions == 8 and trend[-1].rate == pytest.approx(0.4)


def test_alert_fires_for_rising_product_only_and_links_investigation(db_engine, noisy_workspace):
    ws, _ = noisy_workspace
    rules = AlertRules(min_recent_reviews=40, min_baseline_reviews=100, min_recent_mentions=5)
    with session_scope(db_engine) as s:
        run = run_alerts(s, ws, date(2022, 4, 1), tagger_version="test-loud", rules=rules)
        keys = {(a.scope_type, a.scope_id, a.topic) for a in run.alerts}
        assert ("product", "p1", "noise") in keys
        assert not any(sid == "p2" for _, sid, _ in keys)
        a = next(a for a in run.alerts if a.scope_id == "p1")
        assert (a.recent_mentions, a.recent_reviews) == (24, 60)
        assert (a.baseline_mentions, a.baseline_reviews) == (6, 240)  # one per even month of 2021
        assert a.q_value <= 0.05 and a.rate_ratio > 1.5
        assert a.evidence_review_ids and len(a.evidence_review_ids) <= 8
        alert_id = a.alert_id

    with session_scope(db_engine) as s:  # rerunning keeps the existing alert and its status
        set_status(s, ws, alert_id, "dismissed")
    with session_scope(db_engine) as s:
        run_alerts(s, ws, date(2022, 4, 1), tagger_version="test-loud", rules=rules)
        assert s.get(Alert, (ws, alert_id)).status == "dismissed"
        assert len(list_alerts(s, ws, status="dismissed")) == 1

        question, scope = investigation_request(s.get(Alert, (ws, alert_id)))
        signal = investigation_signal(s.get(Alert, (ws, alert_id)))
    assert signal["kind"] == "emerging_issue_alert" and signal["topic"] == "noise"
    assert signal["recent_window"] == "2022-01 to 2022-03" and signal["recent_reviews_mentioning_topic"] > 0
    assert 0 < signal["baseline_share"] < signal["recent_share"] <= 1
    assert "noise" in question.lower() and "January 2022" in question and "March 2022" in question
    assert scope.product_ids == ["p1"] and scope.date_from == date(2022, 1, 1) and scope.date_to == date(2022, 4, 1)
    assert scope.baseline_from == date(2021, 1, 1)

    # The baseline statistics cover exactly the reviews the alert was tested on.
    with session_scope(db_engine) as s:
        stats = scope_stats(s, ws, scope, signal=signal)
    assert (stats.reviews_in_scope, stats.baseline.reviews_in_scope) == (60, 240)
    assert (stats.date_first[:7], stats.date_last[:7]) == ("2022-01", "2022-03")
    assert (stats.baseline.date_first[:7], stats.baseline.date_last[:7]) == ("2021-01", "2021-12")
    assert stats.change.topic_share_points == 37.5  # 24/60 vs 6/240


def test_ongoing_issue_is_continuing_not_new(db_engine, noisy_workspace):
    ws, _ = noisy_workspace
    rules = AlertRules(min_recent_reviews=40, min_baseline_reviews=100, min_recent_mentions=5)
    with session_scope(db_engine) as s:
        run_alerts(s, ws, date(2022, 3, 1), tagger_version="test-loud", rules=rules)
        run = run_alerts(s, ws, date(2022, 4, 1), tagger_version="test-loud", rules=rules)
    assert ("product", "p1", "noise") in run.continuing
    assert not any(a.scope_id == "p1" for a in run.alerts)


def test_no_baseline_means_no_test(db_engine, noisy_workspace):
    ws, _ = noisy_workspace
    with session_scope(db_engine) as s:
        run = run_alerts(s, ws, date(2021, 6, 1), tagger_version="test-loud", rules=AlertRules())
    assert run.pairs_tested == 0 and run.alerts == [] and run.pairs_insufficient_data > 0


def test_long_running_issue_is_one_alert_episode(db_engine):
    """p1 goes from ~5% to 40% 'loud' in Jan 2022 and stays there all year: one alert, whose episode
    keeps extending, rather than a fresh alert every recent_months."""
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    rows, n, month = [], 0, date(2021, 1, 1)
    while month < date(2023, 1, 1):
        for pid in ("p1", "p2"):
            for i in range(20):
                loud = (pid == "p1" and month >= date(2022, 1, 1) and i < 8) or (i == 0 and month.month % 2 == 0)
                rows.append(_review(f"r{n}", pid, "it is loud and annoying" if loud else "works fine and looks nice", month, ws))
                n += 1
        month = add_months(month, 1)
    with session_scope(db_engine) as s:
        review_store.load_batch(s, workspace_id=ws, import_batch_id="b1", source="test", dataset_id=None,
                                products=[product("p1", ws=ws), product("p2", ws=ws)], reviews=rows)
        review_store.embed_missing(s, ws, HashingEmbedder())
    tag_workspace(db_engine, ws, loud_tagger())
    rules = AlertRules(min_recent_reviews=40, min_baseline_reviews=100, min_recent_mentions=5)
    significant_months = []
    month = date(2022, 2, 1)
    while month <= date(2023, 1, 1):
        with session_scope(db_engine) as s:
            run = run_alerts(s, ws, month, tagger_version="test-loud", rules=rules)
            if any(a.scope_id == "p1" for a in run.alerts) or ("product", "p1", "noise") in run.continuing:
                significant_months.append(month)
        month = add_months(month, 1)
    with session_scope(db_engine) as s:
        p1 = [a for a in list_alerts(s, ws) if a.scope_type == "product" and a.scope_id == "p1"]
        assert len(p1) == 1
        assert p1[0].last_significant_as_of == significant_months[-1]
    # the issue stayed significant beyond the first alert's own window, so the episode had to extend
    assert significant_months[-1] > add_months(p1[0].as_of, rules.recent_months)
