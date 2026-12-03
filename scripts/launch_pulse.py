#!/usr/bin/env python3
"""Product Launch Pulse: a product's first N days versus age-matched category peers.

    python scripts/launch_pulse.py candidates [--category headphones]
    python scripts/launch_pulse.py report amz23-p-B0BLD1HN66 [--days 90] [--as-of 2022-10-01]
    python scripts/launch_pulse.py show LP-1a2b3c4d5e
    python scripts/launch_pulse.py investigate LP-1a2b3c4d5e stopped_working

The demo data is historical, so --as-of replays a report as it would have looked
part-way through the launch window.
"""

from __future__ import annotations

import argparse
import sys
import textwrap
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.database.models import LaunchReport  # noqa: E402
from backend.database.session import session_scope  # noqa: E402
from backend.intelligence.aspects import TOPIC_KEYS  # noqa: E402
from backend.intelligence.topic_tagger import load_tagger  # noqa: E402
from backend.services.launch_pulse import (  # noqa: E402
    PulseRules,
    build_report,
    investigation_request,
    investigation_signal,
    launch_candidates,
)
from backend.services.review_store import get_reviews  # noqa: E402

VERDICT = {"worse_than_normal": "▲ WORSE", "better_than_normal": "▼ better", "in_line": "  in line"}


def pct(x) -> str:
    return "-" if x is None else f"{x:.1%}"


def render(s, r: LaunchReport) -> None:
    sm = r.summary
    print(f"\n=== {r.report_id} · Launch Pulse · {r.product_label[:80]}")
    print(
        f"category {r.category} · launch {r.launch_date} ({r.launch_date_source.replace('_', ' ')}) · "
        f"first {r.days_covered} days (to {r.window_end}) · status: {r.status}"
    )
    print(f"launch: {sm['launch_reviews']} reviews, avg {sm['launch_average_rating']}★")
    if r.status == "insufficient_data":
        print(f"  Too few reviews to judge the launch (need {r.rules['min_launch_reviews']}).")
    elif r.status == "no_baseline":
        print(
            f"  No baseline: only {sm['peer_products']} peer product(s) in {r.category} have "
            f"≥{r.rules['min_peer_reviews']} reviews in their own first {r.days_covered} days "
            f"(need {r.rules['min_peers']}). Launch figures are shown without comparison."
        )
    else:
        print(
            f"normal: {sm['peer_products']} {r.category} products over their own first {r.days_covered} days, "
            f"{sm['peer_reviews']} reviews, avg {sm['peer_average_rating']}★"
        )
    print(f"\n{'':10s}{'metric':40s} {'launch':>16s} {'normal (pooled)':>18s} {'peer range':>15s} {'×':>5s} {'q':>7s}")
    shown = [m for m in r.metrics if m["key"] == "negative_share" or m["launch"]["count"] or m.get("verdict") != "in_line"]
    shown.sort(key=lambda m: (m["key"] != "negative_share", m.get("verdict") != "worse_than_normal", -(m["launch"]["rate"] or 0)))
    for m in shown:
        L = m["launch"]
        launch = f"{pct(L['rate'])} ({L['count']}/{L['reviews']})"
        if "peers" in m:
            P = m["peers"]
            peers = f"{pct(P['rate'])} ({P['count']}/{P['reviews']})"
            rng = f"{pct(P['rate_min'])}–{pct(P['rate_max'])}"
            tail = f"{peers:>18s} {rng:>15s} {m['ratio']:5.1f} {m['q_value']:7.2g}"
            verdict = VERDICT[m["verdict"]]
        else:
            tail, verdict = "", ""
        print(f"{verdict:10s}{m['label'][:40]:40s} {launch:>16s} {tail}")
    worse = [m for m in r.metrics if m.get("evidence_review_ids")]
    if worse:
        print("\nEVIDENCE FOR WORSE-THAN-NORMAL TOPICS")
        for m in worse:
            print(f"  {m['label']}")
            by_id = {x.review_id: x for x in get_reviews(s, r.workspace_id, m["evidence_review_ids"])}
            for rid in m["evidence_review_ids"][:3]:
                x = by_id.get(rid)
                if x:
                    print(f"    [{rid}] {x.rating:.0f}★ {x.review_date:%Y-%m-%d}  {textwrap.shorten(x.review_text_clean, 160)}")
    print(
        "\nTests: two-sided Fisher exact vs pooled peers, Benjamini-Hochberg across the metrics above; "
        f"'worse' needs q≤{r.rules['fdr']}, ×≥{r.rules['min_ratio']} and ≥{r.rules['min_mentions']} launch mentions."
    )
    if r.investigation_id:
        print(f"investigation: {r.investigation_id}")


def cmd_candidates(args) -> None:
    with session_scope() as s:
        for c in launch_candidates(s, args.workspace, PulseRules(days=args.days)):
            if args.category and c["category"] != args.category:
                continue
            print(f"{c['product_id']}  {c['category']:22s} launch {c['launch_date']} ({c['source']:12s}) "
                  f"{c['early_reviews']:5d} reviews in first {args.days} days")


def cmd_report(args) -> None:
    version = load_tagger().version
    with session_scope() as s:
        r = build_report(s, args.workspace, args.product_id, as_of=args.as_of, rules=PulseRules(days=args.days), tagger_version=version)
        render(s, r)


def cmd_show(args) -> None:
    with session_scope() as s:
        r = s.get(LaunchReport, (args.workspace, args.report_id))
        if r is None:
            sys.exit(f"report {args.report_id} not found")
        render(s, r)


def cmd_investigate(args) -> None:
    from backend.agents.graph import InvestigationDeps
    from backend.agents.investigation import postgres_checkpointer, start_investigation
    from backend.agents.llm import LLMAnalyst, LLMPlanner
    from backend.config.settings import get_settings
    from backend.database.session import get_engine
    from backend.intelligence.embeddings import get_embedder
    from backend.intelligence.reranking import get_reranker

    with session_scope() as s:
        r = s.get(LaunchReport, (args.workspace, args.report_id))
        if r is None:
            sys.exit(f"report {args.report_id} not found")
        question, scope = investigation_request(r, args.topic)
        signal = investigation_signal(r, args.topic)
    print(f"question: {question}\nscope: {scope.model_dump(mode='json')}")
    deps = InvestigationDeps(
        engine=get_engine(), embedder=get_embedder(), planner=LLMPlanner(), analyst=LLMAnalyst(), reranker=get_reranker()
    )
    with postgres_checkpointer(get_settings().database_url) as cp:
        out = start_investigation(deps, cp, workspace_id=args.workspace, question=question, scope=scope, signal=signal)
    with session_scope() as s:
        s.get(LaunchReport, (args.workspace, args.report_id)).investigation_id = out.investigation_id
    print(f"{out.investigation_id}: {out.status}\nsee it with: python scripts/investigate.py --show {out.investigation_id}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default="demo")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("candidates")
    p.add_argument("--category")
    p.add_argument("--days", type=int, default=PulseRules.days)
    p = sub.add_parser("report")
    p.add_argument("product_id")
    p.add_argument("--days", type=int, default=PulseRules.days)
    p.add_argument("--as-of", type=date.fromisoformat)
    sub.add_parser("show").add_argument("report_id")
    p = sub.add_parser("investigate")
    p.add_argument("report_id")
    p.add_argument("topic", choices=TOPIC_KEYS)
    args = ap.parse_args()
    {"candidates": cmd_candidates, "report": cmd_report, "show": cmd_show, "investigate": cmd_investigate}[args.cmd](args)


if __name__ == "__main__":
    main()
