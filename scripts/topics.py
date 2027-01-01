#!/usr/bin/env python3
"""Complaint topics: tag stored passages, show topic counts and monthly trends.

    python scripts/topics.py tag                                  # (re)tag all passages
    python scripts/topics.py summary --category home_appliances --from 2022-01-01
    python scripts/topics.py trend noise --product amz23-p-B07NVJP82G --from 2021-01-01

Every rate is shown with its counts (mentions / reviews) so small samples are visible.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.database.session import get_engine, session_scope  # noqa: E402
from backend.intelligence.aspects import TOPIC_BY_KEY, TOPIC_KEYS  # noqa: E402
from backend.intelligence.topic_tagger import load_tagger  # noqa: E402
from backend.services.topics import monthly_trend, tag_workspace, topic_summary  # noqa: E402

SMALL_N = 30  # rates over fewer reviews are marked as unreliable


def _scope(args) -> dict:
    return {
        "product_ids": [args.product] if args.product else None,
        "category": args.category,
        "date_from": args.date_from,
        "date_to": args.date_to,
    }


def cmd_tag(args) -> None:
    tagger = load_tagger()
    t0 = time.time()

    def progress(done: int, total: int) -> None:
        print(f"  tagged {done:,}/{total:,} passages ({time.time() - t0:.0f}s)", flush=True)

    result = tag_workspace(get_engine(), args.workspace, tagger, progress=progress)
    print(f"{tagger.version}: {result['mentions']:,} topic mentions in {result['passages']:,} passages")


def cmd_summary(args) -> None:
    with session_scope() as s:
        rows = topic_summary(s, args.workspace, **_scope(args))
    if not rows:
        print("no tagged reviews in scope (run `topics.py tag` first?)")
        return
    print(f"{rows[0].total_reviews:,} analysed reviews in scope\n")
    print(f"{'topic':40s} {'reviews':>8s} {'share':>7s}")
    for r in rows:
        print(f"{TOPIC_BY_KEY[r.topic].label:40s} {r.reviews:8,d} {r.rate:7.1%}")


def cmd_trend(args) -> None:
    with session_scope() as s:
        points = monthly_trend(s, args.workspace, args.topic, **_scope(args))
    print(f"{TOPIC_BY_KEY[args.topic].label}: reviews mentioning it / all reviews, by month")
    peak = max((p.rate or 0 for p in points if p.reviews >= SMALL_N), default=0) or 1
    for p in points:
        if p.reviews == 0:
            print(f"{p.month:%Y-%m}  {'-':>5s} {0:4d}/{0:<5d} (no reviews)")
            continue
        bar = "█" * round(30 * (p.rate or 0) / peak) if p.reviews >= SMALL_N else ""
        note = "  (n<30, unreliable)" if p.reviews < SMALL_N else ""
        print(f"{p.month:%Y-%m}  {p.rate:5.1%} {p.mentions:4d}/{p.reviews:<5d} {bar}{note}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default="demo")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tag")
    for name in ("summary", "trend"):
        p = sub.add_parser(name)
        if name == "trend":
            p.add_argument("topic", choices=TOPIC_KEYS)
        p.add_argument("--product")
        p.add_argument("--category")
        p.add_argument("--from", dest="date_from", type=date.fromisoformat)
        p.add_argument("--to", dest="date_to", type=date.fromisoformat)
    args = ap.parse_args()
    {"tag": cmd_tag, "summary": cmd_summary, "trend": cmd_trend}[args.cmd](args)


if __name__ == "__main__":
    main()
