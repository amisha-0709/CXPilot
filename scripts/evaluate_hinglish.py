"""How well complaints are found in reviews that mix Hindi and English (Hinglish).

Every review in ``datasets/samples/hinglish_reviews.csv`` is invented and has an English twin with the same meaning,
so a complaint missed because of the Hindi can be told apart from one that is missed in any language.

    python scripts/evaluate_hinglish.py          # the summary
    python scripts/evaluate_hinglish.py --misses # and every missed complaint and false alarm
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from math import sqrt
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.ingestion.language_detection import detect_languages  # noqa: E402
from backend.intelligence.embeddings import get_embedder  # noqa: E402
from backend.intelligence.topic_tagger import load_tagger  # noqa: E402

DATA = ROOT / "datasets" / "samples" / "hinglish_reviews.csv"


def share(k: int, n: int) -> str:
    """k of n, with the 95% Wilson interval: the set is small."""
    p, z = k / n, 1.96
    mid, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return f"{k:3d} of {n:3d} = {p:4.0%}  (95% interval {max(0, mid - half):.0%} to {min(1, mid + half):.0%})"


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--misses", action="store_true")
    show = args.parse_args().misses

    rows = list(csv.DictReader(open(DATA, encoding="utf-8")))
    tagger, embedder = load_tagger(), get_embedder()
    for kind in ("hinglish", "english"):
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
    for kind in ("english", "hinglish"):
        print(f"\n{kind.upper()}: {len(bad)} complaints, {len(good)} reviews without one")
        print("  complaint found, as imported today  ", share(sum(counted(r, kind) and found(r, kind) for r in bad), len(bad)))
        print("  read as English                     ", share(sum(counted(r, kind) for r in bad), len(bad)))
        print("  right topic if every one were read  ", share(sum(found(r, kind) for r in bad), len(bad)))
        print("  any topic if every one were read    ", share(sum(bool(r[f'{kind}_topics']) for r in bad), len(bad)))
        print("  false alarm, as imported today      ", share(sum(counted(r, kind) and bool(r[f'{kind}_topics']) for r in good), len(good)))
        print("  false alarm if every one were read  ", share(sum(bool(r[f'{kind}_topics']) for r in good), len(good)))

    print("\nRight topic if read, by topic (Hinglish / English twin, of 5):")
    for topic in dict.fromkeys(r["topic"] for r in bad):
        mine = [r for r in bad if r["topic"] == topic]
        print(f"  {topic:18s} {sum(found(r, 'hinglish') for r in mine)} / {sum(found(r, 'english') for r in mine)}")
    if show:
        print("\nid, language, expected, got:")
        for r in rows:
            wrong = r["hinglish_topics"] if r["topic"] == "none" else not (counted(r, "hinglish") and found(r, "hinglish"))
            if wrong:
                print(f"  {r['id']} {r['hinglish_language']:3s} {r['topic']:16s} {sorted(r['hinglish_topics'])}  {r['hinglish']}")


if __name__ == "__main__":
    main()
