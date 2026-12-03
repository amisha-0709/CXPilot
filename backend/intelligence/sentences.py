"""Sentence splitting for complaint tagging.

Topics are scored per sentence, so praise in one sentence ("Easy to pair") cannot
make a complaint out of the passage it sits in. The splitter is deliberately
simple and deterministic: labelling, training and tagging all use this one.
"""

from __future__ import annotations

import re

_SPLIT = re.compile(r"(?<=[.!?…])[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9])|\s*\n+\s*|(?<=[.!?])\s*(?=[A-Z][a-z])")
MIN_CHARS = 3
MAX_CHARS = 400  # run-on text without punctuation is cut so one sentence never swallows a review


def split_sentences(text: str) -> list[str]:
    """Sentences of ``text``; at least one item for non-empty text."""
    text = (text or "").strip()
    if not text:
        return []
    out: list[str] = []
    for part in _SPLIT.split(text):
        part = part.strip()
        while len(part) > MAX_CHARS:
            cut = part.rfind(" ", 0, MAX_CHARS)
            cut = cut if cut > MAX_CHARS // 2 else MAX_CHARS
            out.append(part[:cut].strip())
            part = part[cut:].strip()
        if len(part) >= MIN_CHARS:
            out.append(part)
    return out or [text[:MAX_CHARS]]
