"""Deterministic text normalisation. The original text is always kept separately."""

from __future__ import annotations

import html
import re

_BR = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]{1,200}>")
_VIDEO = re.compile(r"\[\[VIDEOID:[^\]]*\]\]")
_WS = re.compile(r"\s+")
_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)


def clean_text(text: str | None) -> str:
    """Strip HTML markup and media placeholders, unescape entities, collapse whitespace."""
    if not text:
        return ""
    t = _BR.sub(" ", text)
    t = _VIDEO.sub(" ", t)
    t = _TAG.sub(" ", t)
    t = html.unescape(t)
    return _WS.sub(" ", t).strip()


def word_count(text: str) -> int:
    return len(text.split()) if text else 0


def letter_count(text: str) -> int:
    return len(_LETTER.findall(text)) if text else 0


def normalise_for_dedup(text: str) -> str:
    """Lower-case, letters and digits only; used for exact-duplicate keys."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
