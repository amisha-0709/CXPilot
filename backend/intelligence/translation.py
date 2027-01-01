"""Hindi and mixed Hindi-English review passages, translated into English on this computer.

The topic model, the search and the reranker read English only, so they get the translation. It makes mistakes ("the plug
melted" became "the plug has gone crazy"), so it is never shown as what a customer said: people and the AI analyst
get the original words. Off unless TRANSLATE_HINDI=true. Numbers, cost and limits: docs/topics_and_alerts.md.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Protocol, Sequence

from backend.intelligence.chunking import _sentences

# MIT licence, trained only on data that allows commercial use (says its card). Pinned, so the numbers can be repeated.
MODEL = "altslate/indic-chat-mt-small"
REVISION = "958254078041a484e8fbf1565156c89bc84573a9"
MAX_WORDS = 40  # the model was trained on chat messages; people often write a whole review without a full stop
BATCH = 16


class Translator(Protocol):
    name: str

    def translate(self, texts: Sequence[str]) -> list[str]: ...


def _pieces(text: str) -> list[str]:
    out = []
    text = text.replace("\u0964", "\u0964\n")  # the Hindi full stop
    for start, end in _sentences(text):
        words = text[start:end].split()
        out += [" ".join(words[i : i + MAX_WORDS]) for i in range(0, len(words), MAX_WORDS)]
    return out


class HindiTranslator:
    """Loading needs the ``sentencepiece`` package and, once, a download of 1.9 GB."""

    name = f"{MODEL}@{REVISION[:7]}"

    def __init__(self) -> None:
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

        self._tok = AutoTokenizer.from_pretrained(MODEL, revision=REVISION, src_lang="hi")
        self._model = AutoModelForSeq2SeqLM.from_pretrained(MODEL, revision=REVISION, use_safetensors=True).eval()

    def translate(self, texts: Sequence[str]) -> list[str]:
        pieces = [(i, p) for i, text in enumerate(texts) for p in _pieces(text)]
        done = [""] * len(pieces)
        order = sorted(range(len(pieces)), key=lambda n: len(pieces[n][1]))  # similar lengths together: less padding
        for at in range(0, len(order), BATCH):
            batch = order[at : at + BATCH]
            for n, english in zip(batch, self._batch([pieces[n][1] for n in batch])):
                done[n] = english.strip()
        out: list[list[str]] = [[] for _ in texts]
        for (i, _), english in zip(pieces, done):
            out[i].append(english)
        return [" ".join(filter(None, parts)) for parts in out]

    def _batch(self, texts: list[str]) -> list[str]:
        import torch

        enc = self._tok(texts, return_tensors="pt", padding=True)
        with torch.inference_mode():
            # One beam; the model's card uses 4: slower, as many complaints found, one false alarm more.
            ids = self._model.generate(**enc, forced_bos_token_id=self._tok.get_lang_id("en"), num_beams=1, max_new_tokens=128)
        return self._tok.batch_decode(ids, skip_special_tokens=True)


@lru_cache(maxsize=1)
def get_translator() -> HindiTranslator:
    return HindiTranslator()
