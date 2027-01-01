"""Heavy dependencies of the API (models, LLM clients), created lazily and swappable in tests."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy import Engine


@dataclass
class Services:
    engine: Engine
    database_url: str
    embedder: Callable[[], Any]
    reranker: Callable[[], Any]
    planner: Callable[[], Any]
    analyst: Callable[[], Any]
    tagger: Callable[[], Any]
    translator: Callable[[], Any] = lambda: None  # None: Hindi reviews are not translated
    _cache: dict[str, Any] = field(default_factory=dict)

    def get(self, name: str) -> Any:
        if name not in self._cache:
            self._cache[name] = getattr(self, name)()
        return self._cache[name]

    def investigation_deps(self):
        from backend.agents.graph import InvestigationDeps

        return InvestigationDeps(
            engine=self.engine,
            embedder=self.get("embedder"),
            reranker=self.get("reranker"),
            planner=self.get("planner"),
            analyst=self.get("analyst"),
        )


def default_services() -> Services:
    from backend.config.settings import get_settings
    from backend.database.session import get_engine

    def embedder():
        from backend.intelligence.embeddings import get_embedder

        return get_embedder()

    def reranker():
        from backend.intelligence.reranking import get_reranker

        return get_reranker()

    def planner():
        from backend.agents.llm import LLMPlanner

        return LLMPlanner()

    def analyst():
        from backend.agents.llm import LLMAnalyst

        return LLMAnalyst()

    def tagger():
        from backend.intelligence.topic_tagger import load_tagger

        return load_tagger()

    def translator():
        if not get_settings().translate_hindi:
            return None
        from backend.intelligence.translation import get_translator

        return get_translator()

    url = get_settings().database_url
    return Services(get_engine(url), url, embedder, reranker, planner, analyst, tagger, translator)
