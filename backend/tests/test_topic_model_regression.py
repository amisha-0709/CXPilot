"""Regression checks for the saved topic model with the real embedder.

The mock connector's sentences are ground truth: praise must never be tagged as a
complaint, and each planted complaint must get its topic. The passage-level
tagger this replaced tagged "Easy to pair with my phone." as a connectivity
complaint, which hid the planted launch defect (docs/topics_and_alerts.md).
"""

from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

from backend.connectors.mock import COMPLAINTS, PRAISE
from backend.intelligence.aspects import TOPIC_KEYS
from backend.intelligence.topic_tagger import load_tagger

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def model():
    tagger = load_tagger()
    try:
        from backend.intelligence.embeddings import get_embedder

        embedder = get_embedder()
        embedder.embed(["warm up"])
        tagger.scorer.scores_text(["warm up"])
    except Exception as exc:  # model weights not available offline
        pytest.skip(f"models unavailable: {exc}")
    return tagger, embedder


def _tags(model, texts):
    tagger, embedder = model
    X = np.asarray(embedder.embed(texts), dtype=np.float32)
    return [{k for k, _ in t} for t in tagger.tag_passages(texts, X, embedder)]


def test_saved_model_is_a_pinned_sentence_encoder():
    tagger = load_tagger()
    assert tagger.unit == "sentence" and tagger.scorer.reads_text
    assert tagger.scorer.revision, "the encoder must be pinned to a revision so tags are reproducible"


def test_praise_is_not_a_complaint(model):
    tagged = {s: t for s, t in zip(PRAISE, _tags(model, PRAISE)) if t}
    assert tagged == {}


def test_planted_complaints_get_their_topic(model):
    sentences = [(topic, s) for topic, ss in COMPLAINTS.items() for s in ss]
    tags = _tags(model, [s for _, s in sentences])
    missed = [(topic, s, sorted(t)) for (topic, s), t in zip(sentences, tags) if topic not in t]
    assert missed == []


def test_praise_next_to_a_complaint_does_not_add_topics(model):
    complaint = "The case stopped charging the earbuds."
    mixed = f"Easy to pair with my phone. Battery easily lasts my whole workday. {complaint} Sound quality is great for the price."
    alone, together = _tags(model, [complaint, mixed])
    assert "charging" in alone and together == alone


def test_the_hinglish_set_is_complete():
    """The set that docs/topics_and_alerts.md reports on: 5 complaints for every topic and 20 reviews without one."""
    with open(ROOT / "datasets" / "samples" / "hinglish_reviews.csv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert Counter(r["topic"] for r in rows) == {**dict.fromkeys(TOPIC_KEYS, 5), "none": 20}
    assert {r["also_correct"] for r in rows} <= {"", *TOPIC_KEYS}
    assert len({r["id"] for r in rows}) == len({r["hinglish"] for r in rows}) == len(rows)
