"""Text embeddings for semantic search and clustering.

Default model: sentence-transformers/all-MiniLM-L6-v2 (384 dimensions, CPU
friendly). The ``Embedder`` protocol lets tests inject a deterministic offline
embedder instead of downloading a model.
"""

from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol, Sequence

from backend.config.settings import get_settings


class Embedder(Protocol):
    model_name: str
    dim: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str, batch_size: int = 256) -> None:
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.batch_size = batch_size
        self._model = SentenceTransformer(model_name, device="cpu")
        self._model.max_seq_length = 128  # passages are short; caps cost of outliers
        self.dim = self._model.get_embedding_dimension() if hasattr(
            self._model, "get_embedding_dimension"
        ) else self._model.get_sentence_embedding_dimension()

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = self._model.encode(
            list(texts), batch_size=self.batch_size, normalize_embeddings=True, show_progress_bar=False
        )
        return vectors.tolist()


class HashingEmbedder:
    """Deterministic bag-of-words embedder for tests. Not for production use."""

    model_name = "test-hashing-embedder"

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            for token in re.findall(r"[a-z0-9]+", text.lower()):
                idx = int(hashlib.md5(token.encode()).hexdigest()[:8], 16) % self.dim
                vec[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


@lru_cache(maxsize=1)
def get_embedder() -> Embedder:
    s = get_settings()
    return SentenceTransformerEmbedder(s.embedding_model, s.embedding_batch_size)
