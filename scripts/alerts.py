#!/usr/bin/env python3
"""Emerging-issue alerts on complaint topics (replay mode: the demo data is historical).

    python scripts/alerts.py run --as-of 2022-07-01            # one run; stores alerts
    python scripts/alerts.py scan --from 2021-01-01 --to 2023-07-01   # one run per month
    python scripts/alerts.py list [--status open] [--as-of 2022-07-01]
    python scripts/alerts.py show ALR-202207-1a2b3c4d
    python scripts/alerts.py investigate ALR-202207-1a2b3c4d    # starts a LangGraph investigation
    python scripts/alerts.py dismiss ALR-202207-1a2b3c4d

An investigation started from an alert pauses for approval like any other; resume it with
scripts/investigate.py --resume INV-... --approve|--reject --reviewer NAME.
"""

from __future__ import annotations

import argparse
import sys
import textwrap
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.database.models import Alert  # noqa: E402
from backend.database.session import session_scope  # noqa: E402
from backend.intelligence.aspects import TOPIC_BY_KEY  # noqa: E402
from backend.intelligence.topic_tagger import load_tagger  # noqa: E402
from backend.services.alerts import (  # noqa: E402
    AlertRules,
    add_months,
    investigation_request,
    investigation_signal,
    list_alerts,
    run_alerts,
    set_status,
)
from backend.services.review_store import get_reviews  # noqa: E402


def line(a: Alert) -> str:
    return (
        f"{a.alert_id}  {a.as_of:%Y-%m}  [{a.status}]  {TOPIC_BY_KEY[a.topic].label} · "
        f"{a.scope_type} {a.scope_label[:50]}\n"
        f"    {a.recent_rate:.1%} ({a.recent_mentions}/{a.recent_reviews}) in {a.recent_from:%b %Y}–"
        f"{add_months(a.as_of, -1):%b %Y} vs {a.baseline_rate:.1%} ({a.baseline_mentions}/{a.baseline_reviews}) "
        f"baseline · ×{a.rate_ratio:.1f} · q={a.q_value:.2g}"
    )


def cmd_run(args, rules: AlertRules) -> None:
    version = load_tagger().version
    with session_scope() as s:
        r = run_alerts(s, args.workspace, args.as_of, tagger_version=version, rules=rules)
        print(
            f"as of {r.as_of}: recent {r.recent_from}→{r.as_of}, baseline {r.baseline_from}→{r.recent_from} · "
            f"{r.pairs_tested} scope×topic pairs tested, {r.pairs_insufficient_data} scopes with too few reviews · "
            f"{len(r.alerts)} new alert(s), {len(r.continuing)} continuing"
        )
        for a in r.alerts:
            print(line(a))


def cmd_scan(args, rules: AlertRules) -> None:
    version = load_tagger().version
    cur, total = args.date_from.replace(day=1), 0
    while cur <= args.date_to:
        with session_scope() as s:
            r = run_alerts(s, args.workspace, cur, tagger_version=version, rules=rules)
            total += len(r.alerts)
            cont = f", {len(r.continuing)} continuing" if r.continuing else ""
            print(f"{cur:%Y-%m}: {r.pairs_tested:4d} tested, {len(r.alerts)} new alert(s){cont}")
            for a in r.alerts:
                print("  " + line(a).replace("\n", "\n  "))
        cur = add_months(cur, 1)
    print(f"{total} alert(s) in scan")


def cmd_list(args, _rules) -> None:
    with session_scope() as s:
        alerts = list_alerts(s, args.workspace, status=args.status, as_of=args.as_of)
        for a in alerts:
            print(line(a))
        print(f"{len(alerts)} alert(s)")


def cmd_show(args, _rules) -> None:
    with session_scope() as s:
        a = s.get(Alert, (args.workspace, args.alert_id))
        if a is None:
            sys.exit(f"alert {args.alert_id} not found")
        print(line(a))
        print(f"    test: {a.test} over {a.tests_in_run} pairs · p={a.p_value:.2g} · tagger {a.tagger_version}")
        if a.investigation_id:
            print(f"    investigation: {a.investigation_id}")
        print("\nEVIDENCE (highest-scoring recent reviews tagged with this topic)")
        by_id = {r.review_id: r for r in get_reviews(s, args.workspace, a.evidence_review_ids)}
        for rid in a.evidence_review_ids:
            r = by_id.get(rid)
            if r:
                text = textwrap.shorten(r.review_text_clean, 220)
                print(f"  [{rid}] {r.rating:.0f}★ {r.review_date:%Y-%m-%d}\n      {text}")


def cmd_investigate(args, _rules) -> None:
    from backend.agents.graph import InvestigationDeps
    from backend.agents.investigation import postgres_checkpointer, start_investigation
    from backend.agents.llm import LLMAnalyst, LLMPlanner
    from backend.config.settings import get_settings
    from backend.database.session import get_engine
    from backend.intelligence.embeddings import get_embedder
    from backend.intelligence.reranking import get_reranker

    with session_scope() as s:
        a = s.get(Alert, (args.workspace, args.alert_id))
        if a is None:
            sys.exit(f"alert {args.alert_id} not found")
        if a.investigation_id:
            sys.exit(f"alert already has investigation {a.investigation_id}")
        question, scope = investigation_request(a)
        signal = investigation_signal(a)
    print(f"question: {question}\nscope: {scope.model_dump(mode='json')}")
    deps = InvestigationDeps(
        engine=get_engine(), embedder=get_embedder(), planner=LLMPlanner(), analyst=LLMAnalyst(), reranker=get_reranker()
    )
    with postgres_checkpointer(get_settings().database_url) as cp:
        out = start_investigation(deps, cp, workspace_id=args.workspace, question=question, scope=scope, signal=signal)
    with session_scope() as s:
        set_status(s, args.workspace, args.alert_id, "investigating", investigation_id=out.investigation_id)
    print(f"{out.investigation_id}: {out.status}")
    print(f"see it with: python scripts/investigate.py --show {out.investigation_id}")


def cmd_dismiss(args, _rules) -> None:
    with session_scope() as s:
        set_status(s, args.workspace, args.alert_id, "dismissed")
    print(f"{args.alert_id} dismissed")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default="demo")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--as-of", type=date.fromisoformat, required=True)
    p = sub.add_parser("scan")
    p.add_argument("--from", dest="date_from", type=date.fromisoformat, required=True)
    p.add_argument("--to", dest="date_to", type=date.fromisoformat, required=True)
    for p in sub.choices.values():
        p.add_argument("--recent-months", type=int, default=AlertRules.recent_months)
        p.add_argument("--baseline-months", type=int, default=AlertRules.baseline_months)
        p.add_argument("--min-ratio", type=float, default=AlertRules.min_rate_ratio)
        p.add_argument("--fdr", type=float, default=AlertRules.fdr)
    p = sub.add_parser("list")
    p.add_argument("--status")
    p.add_argument("--as-of", type=date.fromisoformat)
    for name in ("show", "investigate", "dismiss"):
        sub.add_parser(name).add_argument("alert_id")
    args = ap.parse_args()
    rules = AlertRules(
        recent_months=getattr(args, "recent_months", AlertRules.recent_months),
        baseline_months=getattr(args, "baseline_months", AlertRules.baseline_months),
        min_rate_ratio=getattr(args, "min_ratio", AlertRules.min_rate_ratio),
        fdr=getattr(args, "fdr", AlertRules.fdr),
    )
    handlers = {
        "run": cmd_run, "scan": cmd_scan, "list": cmd_list, "show": cmd_show,
        "investigate": cmd_investigate, "dismiss": cmd_dismiss,
    }
    handlers[args.cmd](args, rules)


if __name__ == "__main__":
    main()
