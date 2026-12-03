"""Tag review passages with complaint topics using the passage embeddings already stored.

Two interchangeable scorers share one interface (``scores(X) -> (n, topics)``):

- ``PrototypeScorer``: cosine similarity to each topic's complaint seeds minus a
  share of the similarity to its contrast seeds. Needs no training data.
- ``LinearScorer``: one logistic-regression head per topic over the embedding,
  trained on labelled passages. Stored as a small weight matrix.

``TopicTagger`` turns scores into tags with a per-topic threshold, calibrated on
labelled passages (scripts/evaluate_topics.py) and saved to
``topic_model.json`` next to this file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

import numpy as np

from backend.intelligence.aspects import TAXONOMY_VERSION, TOPICS, Topic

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


@dataclass
class TopicTagger:
    scorer: Scorer
    thresholds: np.ndarray  # (topics,)
    version: str
    topic_keys: tuple[str, ...] = tuple(t.key for t in TOPICS)

    def tag(self, X: np.ndarray) -> list[list[tuple[str, float]]]:
        """For each row of X, the (topic, score) pairs at or above the topic's threshold."""
        S = self.scorer.scores(X)
        hits = S >= self.thresholds
        return [
            [(self.topic_keys[j], float(S[i, j])) for j in np.flatnonzero(hits[i])] for i in range(len(S))
        ]

    def save(self, path: Path = MODEL_PATH, *, metrics: dict | None = None) -> None:
        if not isinstance(self.scorer, LinearScorer):
            raise TypeError("only a trained LinearScorer is saved; prototypes are rebuilt from the taxonomy")
        path.write_text(
            json.dumps(
                {
                    "version": self.version,
                    "taxonomy": TAXONOMY_VERSION,
                    "topics": list(self.topic_keys),
                    # null = never tagged (too few labelled examples to set a threshold)
                    "thresholds": [round(float(t), 4) if np.isfinite(t) else None for t in self.thresholds],
                    "bias": [float(b) for b in self.scorer.b],
                    "weights": [[round(float(w), 5) for w in row] for row in self.scorer.W],
                    "metrics": metrics or {},
                },
                indent=1,
            )
        )


def load_tagger(path: Path = MODEL_PATH) -> TopicTagger:
    data = json.loads(path.read_text())
    if data["taxonomy"] != TAXONOMY_VERSION or tuple(data["topics"]) != tuple(t.key for t in TOPICS):
        raise ValueError(f"{path.name} was trained for {data['taxonomy']}; retrain with scripts/evaluate_topics.py")
    return TopicTagger(
        LinearScorer(np.array(data["weights"]), np.array(data["bias"])),
        np.array([np.inf if t is None else t for t in data["thresholds"]], dtype=np.float32),
        data["version"],
    )
