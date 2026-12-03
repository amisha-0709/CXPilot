"""Split reviews into short passages for embedding and evidence excerpts.

Whole-review embeddings dilute a single complaint inside a long review (measured:
'battery drains fast' matched long laptop reviews at ~0.28 cosine similarity).
Passages of 1-3 sentences keep each point retrievable and give the investigation
assistant a precise excerpt to cite, with character offsets into the clean text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")

TARGET_WORDS = 45
MAX_WORDS = 80
MIN_SENTENCE_WORDS = 4


@dataclass(frozen=True)
class Chunk:
    chunk_index: int
    kind: str  # "title" | "body"
    text: str
    start_char: int | None  # offsets into review_text_clean; None for the title
    end_char: int | None


def _sentences(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for m in _SENTENCE_END.finditer(text):
        if m.start() > start:
            spans.append((start, m.start()))
        start = m.end()
    if start < len(text):
        spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def chunk_review(title: str | None, text_clean: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    if title and len(title.split()) >= 2:
        chunks.append(Chunk(0, "title", title.strip(), None, None))

    groups: list[list[tuple[int, int]]] = []
    current: list[tuple[int, int]] = []
    words = 0
    for s, e in _sentences(text_clean):
        n = len(text_clean[s:e].split())
        # Close the current group when adding this sentence would overshoot.
        if current and words >= MIN_SENTENCE_WORDS and (words + n > MAX_WORDS or words >= TARGET_WORDS):
            groups.append(current)
            current, words = [], 0
        current.append((s, e))
        words += n
    if current:
        if groups and words < MIN_SENTENCE_WORDS:
            groups[-1].extend(current)  # attach a dangling fragment to the previous passage
        else:
            groups.append(current)

    for g in groups:
        start, end = g[0][0], g[-1][1]
        chunks.append(Chunk(len(chunks), "body", text_clean[start:end], start, end))
    return chunks
