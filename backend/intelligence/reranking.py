"""Cross-encoder reranking of retrieved review passages.

Hybrid retrieval (vector + keyword) gives good recall but a rough order; a
cross-encoder reads each (query, passage) pair and scores relevance directly.
Measured on the dev sample: about 0.3-0.7 s for 40 candidates on CPU, and it
moved the only real "screen cracked" and "overheats" complaints to the top.

Scores are logits from an MS MARCO model: above 0 is a clear match; strongly
negative means the passage is not about the query. Callers can use this to say
"no supporting evidence found" instead of presenting weak matches.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Protocol, Sequence

DEFAULT_RERANKER = "cross-encoder/ms-marco-MiniLM-L-6-v2"


class Reranker(Protocol):
    model_name: str

    def score(self, query: str, passages: Sequence[str]) -> list[float]: ...


class CrossEncoderReranker:
    def __init__(self, model_name: str = DEFAULT_RERANKER) -> None:
        from sentence_transformers import CrossEncoder

        self.model_name = model_name
        self._model = CrossEncoder(model_name, device="cpu", max_length=256)

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        if not passages:
            return []
        return [float(s) for s in self._model.predict([(query, p) for p in passages], batch_size=32)]


class KeywordOverlapReranker:
    """Deterministic stand-in for tests: counts shared lower-case words."""

    model_name = "test-keyword-overlap"

    def score(self, query: str, passages: Sequence[str]) -> list[float]:
        q = set(query.lower().split())
        return [float(len(q & set(p.lower().split()))) for p in passages]


@lru_cache(maxsize=1)
def get_reranker() -> Reranker:
    return CrossEncoderReranker()
