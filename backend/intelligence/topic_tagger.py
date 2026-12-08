"""Tag review passages with complaint topics using the passage embeddings already stored.

Two interchangeable scorers share one interface (``scores(X) -> (n, topics)``):

- ``PrototypeScorer``: cosine similarity to each topic's complaint seeds minus a
  share of the similarity to its contrast seeds. Needs no training data.
- ``LinearScorer``: one logistic-regression head per topic over the embedding,
  trained on labelled passages. Stored as a small weight matrix.

``TopicTagger`` turns scores into tags with a per-topic threshold, calibrated on
labelled data (scripts/evaluate_topics.py) and saved to ``topic_model.json``
next to this file.

- ``EncoderScorer``: a sentence encoder fine-tuned on the labelled sentences, with a
  linear head over its mean-pooled output. It reads text, not stored embeddings, and
  is what the saved tagger uses (scripts/train_topic_encoder.py). The encoder weights
  live in a Hugging Face model repo pinned by revision in ``topic_model.json``.

A tagger works on one of two units:

- ``passage``: one score per stored passage embedding.
- ``sentence``: each passage is split into sentences (backend/intelligence/sentences.py),
  every sentence is scored, and the passage gets a topic when any sentence
  reaches the threshold. An optional complaint ``gate`` (probability that the
  sentence reports a problem at all) zeroes the topic scores of sentences
  below ``gate_threshold``. Scoring sentences keeps praise in one sentence
  from turning the passage it sits in into a complaint; the gate stops
  topic-shaped praise ("Battery easily lasts my whole workday") itself.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

from backend.intelligence.aspects import TAXONOMY_VERSION, TOPICS, Topic
from backend.intelligence.sentences import split_sentences

MODEL_PATH = Path(__file__).with_name("topic_model.json")


class Scorer(Protocol):
    def scores(self, X: np.ndarray) -> np.ndarray: ...


def _unit(M: np.ndarray) -> np.ndarray:
    M = np.asarray(M, dtype=np.float32)
    return M / np.maximum(np.linalg.norm(M, axis=1, keepdims=True), 1e-9)


class PrototypeScorer:
    def __init__(self, embedder, topics: Sequence[Topic] = TOPICS, contrast_weight: float = 0.5) -> None:
        self.topics = tuple(topics)
        self.contrast_weight = contrast_weight
        self._pos = [_unit(embedder.embed(list(t.complaint_seeds))) for t in self.topics]
        self._neg = [_unit(embedder.embed(list(t.contrast_seeds))) if t.contrast_seeds else None for t in self.topics]

    def scores(self, X: np.ndarray) -> np.ndarray:
        X = _unit(X)
        out = np.empty((len(X), len(self.topics)), dtype=np.float32)
        for j, (pos, neg) in enumerate(zip(self._pos, self._neg)):
            s = (X @ pos.T).max(axis=1)
            if neg is not None:
                # Penalise only where the passage is closer to praise than to the complaint.
                s = s - self.contrast_weight * np.maximum((X @ neg.T).max(axis=1) - s, 0)
            out[:, j] = s
        return out


class LinearScorer:
    def __init__(self, weights: np.ndarray, bias: np.ndarray) -> None:
        self.W = np.asarray(weights, dtype=np.float32)  # (topics, dim)
        self.b = np.asarray(bias, dtype=np.float32)  # (topics,)

    def scores(self, X: np.ndarray) -> np.ndarray:
        z = _unit(X) @ self.W.T + self.b
        return 1.0 / (1.0 + np.exp(-z))


class EncoderScorer:
    """Fine-tuned transformer encoder + linear head; scores sentences from their text."""

    reads_text = True

    def __init__(self, encoder: str, weights: np.ndarray, bias: np.ndarray, *, revision: str | None = None,
                 max_length: int = 96, batch_size: int = 128) -> None:
        self.encoder, self.revision = encoder, revision
        self.W = np.asarray(weights, dtype=np.float32)  # (topics, hidden)
        self.b = np.asarray(bias, dtype=np.float32)
        self.max_length, self.batch_size = max_length, batch_size
        self._model = self._tok = None

    def _load(self):
        if self._model is None:
            from transformers import AutoModel, AutoTokenizer

            self._tok = AutoTokenizer.from_pretrained(self.encoder, revision=self.revision)
            self._model = AutoModel.from_pretrained(self.encoder, revision=self.revision).eval()

    def pooled(self, texts: Sequence[str]) -> np.ndarray:
        """Mean-pooled last hidden states, (n, hidden). Short texts are batched together."""
        import torch

        self._load()
        out = np.zeros((len(texts), self.W.shape[1]), dtype=np.float32)
        order = np.argsort([len(t) for t in texts], kind="stable")
        with torch.no_grad():
            for k in range(0, len(order), self.batch_size):
                ix = order[k:k + self.batch_size]
                b = self._tok([texts[i] for i in ix], padding=True, truncation=True, max_length=self.max_length,
                              return_tensors="pt")
                h = self._model(**b).last_hidden_state
                m = b["attention_mask"].unsqueeze(-1).to(h.dtype)
                out[ix] = ((h * m).sum(1) / m.sum(1)).numpy()
        return out

    def scores_text(self, texts: Sequence[str]) -> np.ndarray:
        if not len(texts):
            return np.zeros((0, len(self.b)), dtype=np.float32)
        z = self.pooled(texts) @ self.W.T + self.b
        return 1.0 / (1.0 + np.exp(-z))

    def scores(self, X: np.ndarray) -> np.ndarray:
        raise TypeError("EncoderScorer scores text; use TopicTagger.passage_scores")


@dataclass
class TopicTagger:
    scorer: Scorer
    thresholds: np.ndarray  # (topics,)
    version: str
    topic_keys: tuple[str, ...] = tuple(t.key for t in TOPICS)
    gate: LinearScorer | None = None  # (1, dim): probability that a sentence reports any problem
    gate_threshold: float = 0.5
    unit: str = "passage"  # passage | sentence

    def scores(self, X: np.ndarray) -> np.ndarray:
        """Topic scores for each row of X (passage or sentence embeddings, by ``unit``)."""
        S = self.scorer.scores(X)
        if self.gate is not None:
            S = np.where(self.gate.scores(X)[:, :1] >= self.gate_threshold, S, 0.0).astype(np.float32)
        return S

    def tag(self, X: np.ndarray) -> list[list[tuple[str, float]]]:
        """For each row of X, the (topic, score) pairs at or above the topic's threshold."""
        return self._hits(self.scores(X))

    def passage_scores(self, texts: Sequence[str], embeddings: np.ndarray, embedder=None) -> np.ndarray:
        """Topic scores per passage. Sentence taggers embed the sentences of multi-sentence
        passages with ``embedder``; single-sentence passages reuse their stored embedding."""
        if self.unit == "passage":
            return self.scores(embeddings)
        if getattr(self.scorer, "reads_text", False):
            owner = [i for i, t in enumerate(texts) for _ in split_sentences(t)]
            S = self.scorer.scores_text([s for t in texts for s in split_sentences(t)])
            out = np.zeros((len(texts), len(self.topic_keys)), dtype=np.float32)
            if owner:
                np.maximum.at(out, np.asarray(owner, dtype=int), S)
            return out
        owner: list[int] = []
        rows: list[np.ndarray | None] = []
        to_embed: list[str] = []
        for i, (text, e) in enumerate(zip(texts, embeddings)):
            sents = split_sentences(text)
            if len(sents) <= 1 and (not sents or sents[0] == (text or "").strip()):
                owner.append(i)
                rows.append(np.asarray(e, dtype=np.float32))
                continue
            for sentence in sents:
                owner.append(i)
                rows.append(None)
                to_embed.append(sentence)
        if to_embed:
            if embedder is None:
                raise ValueError("a sentence tagger needs an embedder for multi-sentence passages")
            new = iter(np.asarray(embedder.embed(to_embed), dtype=np.float32))
            rows = [r if r is not None else next(new) for r in rows]
        S = self.scores(np.stack(rows)) if rows else np.zeros((0, len(self.topic_keys)), dtype=np.float32)
        out = np.zeros((len(texts), len(self.topic_keys)), dtype=np.float32)
        np.maximum.at(out, np.asarray(owner, dtype=int), S)
        return out

    def tag_passages(self, texts: Sequence[str], embeddings: np.ndarray, embedder=None) -> list[list[tuple[str, float]]]:
        return self._hits(self.passage_scores(texts, embeddings, embedder))

    def _hits(self, S: np.ndarray) -> list[list[tuple[str, float]]]:
        hits = S >= self.thresholds
        return [
            [(self.topic_keys[j], float(S[i, j])) for j in np.flatnonzero(hits[i])] for i in range(len(S))
        ]

    def save(self, path: Path = MODEL_PATH, *, metrics: dict | None = None) -> None:
        if not isinstance(self.scorer, (LinearScorer, EncoderScorer)):
            raise TypeError("only a trained scorer is saved; prototypes are rebuilt from the taxonomy")
        data = {
            "version": self.version,
            "taxonomy": TAXONOMY_VERSION,
            "unit": self.unit,
            "topics": list(self.topic_keys),
            # null = never tagged (too few labelled examples to set a threshold)
            "thresholds": [round(float(t), 4) if np.isfinite(t) else None for t in self.thresholds],
            "bias": [float(b) for b in self.scorer.b],
            "weights": [[round(float(w), 5) for w in row] for row in self.scorer.W],
        }
        if isinstance(self.scorer, EncoderScorer):
            data["encoder"] = {"repo": self.scorer.encoder, "revision": self.scorer.revision,
                               "max_length": self.scorer.max_length, "pooling": "mean"}
        if self.gate is not None:
            data["gate"] = {
                "threshold": self.gate_threshold,
                "bias": float(self.gate.b[0]),
                "weights": [round(float(w), 5) for w in self.gate.W[0]],
            }
        data["metrics"] = metrics or {}
        path.write_text(json.dumps(data, indent=1))


def load_tagger(path: Path = MODEL_PATH) -> TopicTagger:
    data = json.loads(path.read_text())
    if data["taxonomy"] != TAXONOMY_VERSION or tuple(data["topics"]) != tuple(t.key for t in TOPICS):
        raise ValueError(f"{path.name} was trained for {data['taxonomy']}; retrain with scripts/evaluate_topics.py")
    gate = data.get("gate")
    enc = data.get("encoder")
    scorer = (EncoderScorer(enc["repo"], np.array(data["weights"]), np.array(data["bias"]), revision=enc.get("revision"),
                            max_length=enc.get("max_length", 96))
              if enc else LinearScorer(np.array(data["weights"]), np.array(data["bias"])))
    return TopicTagger(
        scorer,
        np.array([np.inf if t is None else t for t in data["thresholds"]], dtype=np.float32),
        data["version"],
        gate=LinearScorer(np.array([gate["weights"]]), np.array([gate["bias"]])) if gate else None,
        gate_threshold=gate["threshold"] if gate else 0.5,
        unit=data.get("unit", "passage"),
    )
