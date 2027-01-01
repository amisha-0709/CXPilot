#!/usr/bin/env python3
"""Run an evidence-backed investigation from the command line.

    python scripts/investigate.py "Why are customers unhappy with laptop batteries?"
    python scripts/investigate.py "..." --category laptops --focus negative
    python scripts/investigate.py --resume INV-1234abcd --approve --reviewer you@company.com --notes "..."
    python scripts/investigate.py --resume INV-1234abcd --reject  --reviewer you@company.com
    python scripts/investigate.py --show INV-1234abcd

The run pauses before any action is created as approved; approve or reject it
later with --resume (works from a new process: state is stored in Postgres).
"""

from __future__ import annotations

import argparse
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.agents.graph import InvestigationDeps  # noqa: E402
from backend.agents.investigation import (  # noqa: E402
    get_investigation,
    postgres_checkpointer,
    resume_investigation,
    start_investigation,
)
from backend.agents.llm import LLMAnalyst, LLMPlanner  # noqa: E402
from backend.agents.schemas import ApprovalDecision, InvestigationScope  # noqa: E402
from backend.config.settings import get_settings  # noqa: E402
from backend.database.session import get_engine  # noqa: E402
from backend.intelligence.embeddings import get_embedder  # noqa: E402
from backend.intelligence.reranking import get_reranker  # noqa: E402


def wrap(text: str, indent: str = "  ") -> str:
    return textwrap.fill(text or "", width=100, initial_indent=indent, subsequent_indent=indent)


def show(out) -> None:
    s = out.state
    print(f"\n=== {out.investigation_id} · status: {out.status}")
    if out.error:
        print(wrap(f"error: {out.error}"))
        return
    if s.get("plan"):
        print(f"plan: queries={s['plan']['search_queries']} scope={s['scope']}")
    st = s.get("stats") or {}
    if st:
        print(
            f"scope: {st['reviews_in_scope']} analysed reviews, {st['products_in_scope']} products, "
            f"{st['date_first']} → {st['date_last']}, avg {st['average_rating']}★, "
            f"1-3★ share {st['negative_share']}"
        )
        if base := st.get("baseline"):
            print(
                f"baseline: {base['reviews_in_scope']} analysed reviews, {base['products_in_scope']} products, "
                f"{base['date_first']} → {base['date_last']}, avg {base['average_rating']}★, "
                f"1-3★ share {base['negative_share']}"
            )
    a = s.get("analysis") or {}
    if a:
        print("\nSUMMARY\n" + wrap(a["summary"]))
        print("\nFINDINGS")
        for f in a["findings"]:
            print(wrap(f"• [{f['confidence']}] {f['statement']} ({', '.join(f['evidence'])})"))
        print("\nUNCERTAINTY\n" + wrap(a["uncertainty"]))
    v = s.get("verification") or {}
    if v.get("removed"):
        print("\nREMOVED BY VERIFICATION")
        for r in v["removed"]:
            print(wrap(f"✗ {r['statement']} — {r['reason']}"))
    if v.get("removed_sentences"):
        print("\nSENTENCES REMOVED FROM SUMMARY/UNCERTAINTY")
        for r in v["removed_sentences"]:
            print(wrap(f"✗ [{r['field']}] {r['sentence']} — {r['reason']}"))
    if s.get("evidence"):
        print("\nEVIDENCE")
        for e in s["evidence"]:
            rel = "" if e["relevance"] is None else f" rel={e['relevance']:.1f}"
            print(wrap(f"{e['label']} [{e['review_id']}] {e['rating']}★ {e['review_date']}{rel} · {(e['product_name'] or '')[:50]}"))
            print(wrap(f"\"{e['excerpt'][:220]}\"", "      "))
    rec = (a or {}).get("recommended_action")
    if rec:
        print(f"\nRECOMMENDED ACTION ({s.get('action_id')}): {rec['title']}")
        print(wrap(f"{rec['department']} · priority {rec['priority']} · evidence {', '.join(rec['evidence'])}"))
        print(wrap(rec["description"]))
        print(wrap(f"next step: {rec['next_step']}"))
    if out.pending_approval:
        print(f"\n⏸  Awaiting approval. Resume with:\n  python scripts/investigate.py --resume {out.investigation_id} --approve|--reject --reviewer NAME")
    if s.get("decision"):
        d = s["decision"]
        print(f"\ndecision: {d['decision']} by {d['reviewer']} {('— ' + d['notes']) if d.get('notes') else ''}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("question", nargs="?")
    ap.add_argument("--workspace-id", default="demo")
    ap.add_argument("--category")
    ap.add_argument("--product", action="append", dest="products", help="product_id; repeatable")
    ap.add_argument("--focus", choices=["negative", "positive", "all"])
    ap.add_argument("--model", help="Override LLM model (Claude model id, or OpenRouter id when using OpenRouter)")
    ap.add_argument("--resume")
    ap.add_argument("--show")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--approve", action="store_true")
    g.add_argument("--reject", action="store_true")
    ap.add_argument("--reviewer", default="cli-user")
    ap.add_argument("--notes")
    args = ap.parse_args()

    settings = get_settings()
    deps = InvestigationDeps(
        engine=get_engine(),
        embedder=get_embedder(),
        reranker=get_reranker(),
        planner=LLMPlanner(args.model),
        analyst=LLMAnalyst(args.model),
    )
    with postgres_checkpointer(settings.database_url) as cp:
        if args.show:
            show(get_investigation(deps, cp, args.workspace_id, args.show))
        elif args.resume:
            if not (args.approve or args.reject):
                ap.error("--resume needs --approve or --reject")
            decision = ApprovalDecision(
                decision="approve" if args.approve else "reject", reviewer=args.reviewer, notes=args.notes
            )
            show(resume_investigation(deps, cp, workspace_id=args.workspace_id, investigation_id=args.resume, decision=decision))
        else:
            if not args.question:
                ap.error("a question is required")
            fields = {
                k: v
                for k, v in {"product_category": args.category, "product_ids": args.products, "rating_focus": args.focus}.items()
                if v
            }
            scope = InvestigationScope(**fields) if fields else None
            show(start_investigation(deps, cp, workspace_id=args.workspace_id, question=args.question, scope=scope))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
