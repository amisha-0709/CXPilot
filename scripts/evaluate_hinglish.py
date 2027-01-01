"""How well complaints are found in reviews that mix Hindi and English (Hinglish).

Every review in ``datasets/samples/hinglish_reviews.csv`` is invented and has an English twin with the same meaning,
so a complaint missed because of the Hindi can be told apart from one that is missed in any language.

    python scripts/evaluate_hinglish.py          # the summary
    python scripts/evaluate_hinglish.py --misses # and every missed complaint and false alarm
    python scripts/evaluate_hinglish.py --translate                  # also after translation into English
    python scripts/evaluate_hinglish.py --translate --chat-spelling  # the same with "nhi", "bhot", "h"

``--translate`` is an experiment, the app does not use it. It needs ``pip install sentencepiece`` and downloads 1.9 GB once.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from collections import Counter
from math import sqrt
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.ingestion.language_detection import HINDI_WORDS, detect_languages  # noqa: E402
from backend.intelligence.embeddings import get_embedder  # noqa: E402
from backend.intelligence.topic_tagger import load_tagger  # noqa: E402

DATA = ROOT / "datasets" / "samples" / "hinglish_reviews.csv"

# MIT licence, trained only on data that allows commercial use (says its card). Pinned, so the numbers can be repeated.
TRANSLATOR = ("altslate/indic-chat-mt-small", "958254078041a484e8fbf1565156c89bc84573a9")
# How many people type these words in chats and reviews.
CHAT_SPELLING = {
    "hai": "h", "hain": "h", "nahi": "nhi", "bahut": "bhot", "mein": "me", "raha": "rha", "rahe": "rhe", "rahi": "rhi", "gaya": "gya",
    "gayi": "gyi", "gaye": "gye", "karta": "krta", "karti": "krti", "karne": "krne", "karna": "krna", "karo": "kro", "kar": "kr",
    "kharab": "khrab", "kuch": "kch", "accha": "acha", "jata": "jta", "jati": "jti", "hota": "hta", "hoti": "hti", "phone": "fone",
    "product": "prdct", "quality": "qlty", "problem": "prblm", "please": "plz", "aur": "or", "bilkul": "blkl", "paisa": "pesa",
}


def chat_spelling(text: str) -> str:
    return re.sub(r"[a-z]+", lambda m: CHAT_SPELLING.get(m.group(), m.group()), text.lower()).rstrip(".")


def translate(texts: list[str]) -> list[str]:
    import torch
    from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

    name, revision = TRANSLATOR
    tok = AutoTokenizer.from_pretrained(name, revision=revision, src_lang="hi")
    model = AutoModelForSeq2SeqLM.from_pretrained(name, revision=revision, use_safetensors=True).eval()
    out: list[str] = []
    started = time.time()
    for i in range(0, len(texts), 16):
        batch = tok(texts[i : i + 16], return_tensors="pt", padding=True)
        with torch.inference_mode():
            ids = model.generate(**batch, forced_bos_token_id=tok.get_lang_id("en"), num_beams=1, max_new_tokens=128)  # the card uses 4: slower, 81 found too, 1 false alarm
        out += [t.strip() for t in tok.batch_decode(ids, skip_special_tokens=True)]
    print(f"Translated {len(texts)} reviews, {(time.time() - started) / len(texts):.2f} seconds each")
    return out


def share(k: int, n: int) -> str:
    """k of n, with the 95% Wilson interval: the set is small."""
    p, z = k / n, 1.96
    mid, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{k:3d} of {n:3d} = {p:4.0%}  (95% interval {max(0, mid - half):.0%} to {min(1, mid + half):.0%})"


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--misses", action="store_true")
    args.add_argument("--translate", action="store_true")
    args.add_argument("--chat-spelling", action="store_true")
    opts = args.parse_args()

    rows = list(csv.DictReader(open(DATA, encoding="utf-8")))
    if opts.chat_spelling:
        for r in rows:
            r["hinglish"] = chat_spelling(r["hinglish"])
    kinds = ["english", "hinglish"]
    if opts.translate:
        kinds.append("translated")
        for r, text in zip(rows, translate([r["hinglish"] for r in rows])):
            r["translated"] = text
            r["picked"] = bool(HINDI_WORDS & set(re.findall(r"[a-z]+", r["hinglish"].lower())))
        print(f"Has a word from HINDI_WORDS, so the app could pick it for translation: {sum(r['picked'] for r in rows)} of {len(rows)}")
    tagger, embedder = load_tagger(), get_embedder()
    for kind in kinds:
        texts = [r[kind] for r in rows]
        tags = tagger.tag_passages(texts, np.asarray(embedder.embed(texts), dtype=np.float32), embedder)
        for r, t, lang in zip(rows, tags, detect_languages(texts)):
            r[f"{kind}_topics"], r[f"{kind}_language"] = {k for k, _ in t}, lang.language

    def found(r: dict, kind: str) -> bool:
        return bool(r[f"{kind}_topics"] & {r["topic"], r["also_correct"]})

    def counted(r: dict, kind: str) -> bool:
        return r[f"{kind}_language"] == "en"

    bad = [r for r in rows if r["topic"] != "none"]
    good = [r for r in rows if r["topic"] == "none"]
    print("Language label of the Hinglish reviews:", dict(Counter(r["hinglish_language"] for r in rows)))
    for kind in kinds:
        print(f"\n{kind.upper()}: {len(bad)} complaints, {len(good)} reviews without one")
        print("  complaint found, as imported today  ", share(sum(counted(r, kind) and found(r, kind) for r in bad), len(bad)))
        print("  read as English                     ", share(sum(counted(r, kind) for r in bad), len(bad)))
        print("  right topic if every one were read  ", share(sum(found(r, kind) for r in bad), len(bad)))
        print("  any topic if every one were read    ", share(sum(bool(r[f'{kind}_topics']) for r in bad), len(bad)))
        print("  false alarm, as imported today      ", share(sum(counted(r, kind) and bool(r[f'{kind}_topics']) for r in good), len(good)))
        print("  false alarm if every one were read  ", share(sum(bool(r[f'{kind}_topics']) for r in good), len(good)))
    if opts.translate:  # the others are read as they are, like today
        hits = sum(counted(r, k) and found(r, k) for r in bad for k in ["translated" if r["picked"] else "hinglish"])
        print("  found if only the picked are translated ", share(hits, len(bad)))

    last = kinds[-1]  # the translation when there is one
    print(f"\nRight topic if read, by topic ({last} / English twin, of 5):")
    for topic in dict.fromkeys(r["topic"] for r in bad):
        mine = [r for r in bad if r["topic"] == topic]
        print(f"  {topic:18s} {sum(found(r, last) for r in mine)} / {sum(found(r, 'english') for r in mine)}")
    if opts.misses:
        print("\nid, language, expected, got:")
        for r in rows:
            topics = r[f"{last}_topics"]
            if topics if r["topic"] == "none" else not (counted(r, last) and found(r, last)):
                print(f"  {r['id']} {r[f'{last}_language']:3s} {r['topic']:16s} {sorted(topics)}  {r['hinglish']}"
                      + (f"  =>  {r['translated']}" if opts.translate else ""))


if __name__ == "__main__":
    main()
