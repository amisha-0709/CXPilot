"""The real API with small stand-ins for the downloaded models, for scripts/check.py only.

Search and tagging use the same stand-ins as the API tests, so nothing is downloaded. The planner and
analyst are the real LLM classes: scripts/check.py points them at a local stand-in for the AI provider.
"""

from backend.api.main import app
from backend.api.services import default_services
from backend.intelligence.embeddings import HashingEmbedder
from backend.intelligence.reranking import KeywordOverlapReranker
from backend.tests.test_topics_alerts import loud_tagger

services = default_services()
services.embedder, services.reranker, services.tagger = HashingEmbedder, KeywordOverlapReranker, loud_tagger
app.state.services = services
