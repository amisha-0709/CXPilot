"""LangGraph investigation workflow.

    start → plan → retrieve ─┬─(no relevant evidence)→ insufficient ─────────────┐
                             └→ analyze → verify ─┬─(no action)──────────────────┤
                                                  └→ propose → approval ⏸ → apply → finalize → END

* plan / analyze: LLM with structured output (retried on transient errors).
* retrieve / verify / propose / apply / finalize: deterministic Python + SQL.
* approval: ``interrupt()`` pauses the run; state is checkpointed in Postgres and
  resumed with ``Command(resume=ApprovalDecision)``, even from another process.

Every node that writes to the database is idempotent, because LangGraph re-runs
the interrupted node from its start when a run is resumed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, time, timezone
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, interrupt
from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert

from backend.agents.llm import Analyst, Planner
from backend.agents.schemas import (
    AnalysisResult,
    ApprovalDecision,
    EvidenceItem,
    InvestigationScope,
    ScopeStats,
    WindowStats,
)
from backend.database.models import Investigation
from backend.database.session import session_scope
from backend.intelligence.embeddings import Embedder
from backend.intelligence.reranking import Reranker
from backend.services import actions, review_store
from backend.services.scope import product_catalogue, scope_stats, segments

ACTOR = "cxpilot-investigator"


class InvestigationState(TypedDict, total=False):
    workspace_id: str
    investigation_id: str
    question: str
    scope_override: dict | None
    signal: dict | None
    plan: dict
    scope: dict
    stats: dict
    evidence: list[dict]
    analysis: dict
    verification: dict
    action_id: str | None
    decision: dict | None
    status: str


@dataclass
class InvestigationDeps:
    engine: Engine
    embedder: Embedder
    planner: Planner
    analyst: Analyst
    reranker: Reranker | None = None
    evidence_per_query: int = 10
    max_evidence: int = 15
    # Cross-encoder logits below this mean "not about the question" (see reranking.py).
    min_relevance: float = -5.0


# --------------------------------------------------------------------- helpers


_TRANSIENT_PROVIDER_ERRORS = (
    "APITimeoutError", "APIConnectionError", "RateLimitError", "InternalServerError",
    "OverloadedError", "ServiceUnavailableError", "GatewayTimeoutError",
)


def is_transient_llm_error(exc: BaseException) -> bool:
    """Retry timeouts, dropped connections, rate limits, provider 5xx and malformed
    structured output. Programming and validation errors fail immediately."""
    from langchain_core.exceptions import OutputParserException

    transient: list[type[BaseException]] = [TimeoutError, ConnectionError, OutputParserException]
    for module_name in ("openai", "anthropic"):
        try:
            mod = __import__(module_name)
        except ImportError:
            continue
        for name in _TRANSIENT_PROVIDER_ERRORS:
            if isinstance(getattr(mod, name, None), type):
                transient.append(getattr(mod, name))
    return isinstance(exc, tuple(transient))


# "24,260" is one number; the lookbehind stops a match from starting mid-number.
_NUMBER = re.compile(r"(?<![A-Za-z\d.,])((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(%?)")
_LABEL = re.compile(r"^E\d+$")


def _numbers_in(text: str, *, percent: bool | None = None) -> set[float]:
    """Numbers in text. percent=True: only "40%"-style; False: only plain numbers; None: all."""
    out = set()
    for n, pct in _NUMBER.findall(text or ""):
        if percent is None or bool(pct) == percent:
            out.add(float(n.replace(",", "")))
    return out


def allowed_numbers(stats: ScopeStats, excerpts: list[str]) -> set[float]:
    """Plain numbers a finding may contain: deterministic stats, the 1-5 rating scale, cited text."""
    allowed: set[float] = {1.0, 2.0, 3.0, 4.0, 5.0}
    for w in _windows(stats):
        allowed |= {float(w.reviews_in_scope), float(w.products_in_scope)}
        allowed |= {float(v) for v in w.rating_distribution.values()}
        if w.average_rating is not None:
            allowed.add(round(w.average_rating, 2))
            allowed.add(round(w.average_rating, 1))
        if w.negative_share is not None:
            allowed.add(w.negative_share)
        for d in (w.date_first, w.date_last):
            if d:
                allowed |= _numbers_in(d.replace("-", " "))
    if stats.change:  # text says "fell by 0.4", so the sign is dropped
        allowed |= {abs(v) for v in stats.change.model_dump().values() if v is not None}
    for text in excerpts:
        allowed |= _numbers_in(text, percent=False)
    for v in _signal_values(stats):
        allowed |= {v, round(v, 2), round(v, 1), float(round(v))}
    return allowed


def _windows(stats: ScopeStats) -> list[WindowStats]:
    """The scope itself and, when there is one, its baseline window."""
    return [stats, stats.baseline] if stats.baseline else [stats]


def _signal_values(stats: ScopeStats) -> list[float]:
    """Numeric values in the triggering signal (alert / Launch Pulse statistics), at any depth."""
    out: list[float] = []

    def walk(v):
        if isinstance(v, bool):
            return
        if isinstance(v, (int, float)):
            out.append(float(v))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
        elif isinstance(v, str):
            out.extend(_numbers_in(v.replace("-", " "), percent=False))

    walk(stats.signal or {})
    return out


def allowed_percentages(stats: ScopeStats, excerpts: list[str]) -> set[float]:
    """Percentages must come from a computed share or a percentage written in cited text."""
    allowed: set[float] = set()
    for w in _windows(stats):
        if w.negative_share is not None:
            pct = w.negative_share * 100
            allowed |= {round(pct, 1), float(round(pct))}
    for v in _signal_values(stats):
        if 0 <= v <= 1:  # shares in the signal may be quoted as percentages
            allowed |= {round(v * 100, 1), float(round(v * 100))}
    for text in excerpts:
        allowed |= _numbers_in(text, percent=True)
    return allowed


def verify_analysis(
    analysis: AnalysisResult, evidence: list[EvidenceItem], stats: ScopeStats
) -> tuple[AnalysisResult, dict]:
    """Drop findings/actions whose citations or numbers cannot be traced to the inputs."""
    by_label = {e.label: e for e in evidence}
    removed: list[dict] = []
    kept = []
    for f in analysis.findings:
        labels = [lbl for lbl in f.evidence if _LABEL.match(lbl) and lbl in by_label]
        if not labels:
            removed.append({"statement": f.statement, "reason": "no valid evidence citation"})
            continue
        cited = [by_label[lbl].excerpt for lbl in labels]
        plain_ok, pct_ok = allowed_numbers(stats, cited), allowed_percentages(stats, cited)
        unsupported = sorted(
            [n for n in _numbers_in(f.statement, percent=False) if n not in plain_ok]
            + [n for n in _numbers_in(f.statement, percent=True) if n not in pct_ok]
        )
        if unsupported:
            removed.append({"statement": f.statement, "reason": f"unsupported numbers {unsupported}"})
            continue
        kept.append(f.model_copy(update={"evidence": labels}))

    action = analysis.recommended_action
    action_note = None
    if action is not None:
        labels = [lbl for lbl in action.evidence if lbl in by_label]
        if not labels or not kept:
            action_note = "recommended action dropped: no verified findings or evidence"
            action = None
        else:
            action = action.model_copy(update={"evidence": labels})

    # Free text: numbers must trace to the stats, any evidence excerpt, or the evidence count.
    excerpts = [e.excerpt for e in evidence]
    plain_ok = allowed_numbers(stats, excerpts) | {float(len(evidence))}
    pct_ok = allowed_percentages(stats, excerpts)
    text_updates: dict[str, str] = {}
    removed_sentences: list[dict] = []
    for field in ("summary", "uncertainty"):
        text, dropped = _drop_unsupported_sentences(getattr(analysis, field), plain_ok, pct_ok)
        if dropped:
            text_updates[field] = text
            removed_sentences += [{"field": field, **d} for d in dropped]

    verified = analysis.model_copy(update={"findings": kept, "recommended_action": action, **text_updates})
    report = {
        "findings_received": len(analysis.findings),
        "findings_kept": len(kept),
        "removed": removed,
        "removed_sentences": removed_sentences,
        "action_note": action_note,
    }
    return verified, report


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")


def _drop_unsupported_sentences(
    text: str, plain_ok: set[float], pct_ok: set[float]
) -> tuple[str, list[dict]]:
    """Remove sentences that state a number not traceable to the inputs."""
    kept, dropped = [], []
    for sentence in _SENTENCE_END.split(text or ""):
        bad = sorted(
            [n for n in _numbers_in(sentence, percent=False) if n not in plain_ok]
            + [n for n in _numbers_in(sentence, percent=True) if n not in pct_ok]
        )
        if bad:
            dropped.append({"sentence": sentence, "reason": f"unsupported numbers {bad}"})
        else:
            kept.append(sentence)
    return " ".join(kept), dropped


def _hit_key(h) -> float:
    return h.relevance if h.relevance is not None else h.score


_WORD = re.compile(r"[a-z]+")


def _tokens(text: str) -> set[str]:
    return set(_WORD.findall((text or "").lower()))


def _near_duplicate(a: set[str], b: set[str], threshold: float = 0.6) -> bool:
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= threshold


def select_diverse_evidence(per_query: list[list], max_items: int) -> list:
    """Pick evidence round-robin across search queries, skipping repeated reviews and
    near-duplicate excerpts, so one phrasing ("stopped working") cannot fill every slot.
    Each list must be sorted best-first; the result is sorted best-first."""
    chosen, seen_ids, seen_tokens = [], set(), []
    queues = [list(q) for q in per_query]
    while len(chosen) < max_items and any(queues):
        for q in queues:
            while q:
                h = q.pop(0)
                toks = _tokens(h.excerpt)
                if h.review_id in seen_ids or any(_near_duplicate(toks, t) for t in seen_tokens):
                    continue
                chosen.append(h)
                seen_ids.add(h.review_id)
                seen_tokens.append(toks)
                break
            if len(chosen) >= max_items:
                break
    return sorted(chosen, key=lambda h: -_hit_key(h))


def _search_filters(scope: InvestigationScope) -> dict[str, Any]:
    f: dict[str, Any] = {
        "product_ids": scope.product_ids or None,
        "product_category": scope.product_category,
        "date_from": datetime.combine(scope.date_from, time.min, timezone.utc) if scope.date_from else None,
        "date_to": datetime.combine(scope.date_to, time.min, timezone.utc) if scope.date_to else None,
    }
    if scope.rating_focus == "negative":
        f["max_rating"] = 3
    elif scope.rating_focus == "positive":
        f["min_rating"] = 4
    return f


# ----------------------------------------------------------------------- graph


def build_graph(deps: InvestigationDeps, checkpointer=None):
    def start(state: InvestigationState) -> dict:
        with session_scope(deps.engine) as s:
            review_store.ensure_workspace(s, state["workspace_id"])
            s.execute(
                insert(Investigation)
                .values(
                    workspace_id=state["workspace_id"],
                    investigation_id=state["investigation_id"],
                    question=state["question"],
                    scope=state.get("scope_override") or {},
                    status="running",
                    result={},
                    evidence_review_ids=[],
                    model=getattr(deps.analyst, "model_name", None),
                )
                .on_conflict_do_nothing()
            )
        return {"status": "running"}

    def plan(state: InvestigationState) -> dict:
        ws = state["workspace_id"]
        with session_scope(deps.engine) as s:
            catalogue = product_catalogue(s, ws)
            segs = segments(s, ws)
        proposal = deps.planner(state["question"], catalogue, segs)
        known_ids = {p["product_id"] for p in catalogue}
        scope = InvestigationScope(
            product_ids=[p for p in proposal.product_ids if p in known_ids],
            product_category=proposal.product_category if proposal.product_category in segs else None,
            date_from=proposal.date_from,
            date_to=proposal.date_to,
            rating_focus=proposal.rating_focus,
        )
        override = state.get("scope_override") or {}
        if override:  # explicit user filters win over the planner
            scope = scope.model_copy(update={k: v for k, v in InvestigationScope(**override).model_dump().items() if k in override})
        return {"plan": proposal.model_dump(mode="json"), "scope": scope.model_dump(mode="json")}

    def retrieve(state: InvestigationState) -> dict:
        ws = state["workspace_id"]
        scope = InvestigationScope(**state["scope"])
        filters = _search_filters(scope)
        per_query: list[list[review_store.ReviewHit]] = []
        with session_scope(deps.engine) as s:
            stats = scope_stats(s, ws, scope, signal=state.get("signal"))
            for q in state["plan"]["search_queries"]:
                hits = review_store.search_reviews(
                    s, ws, q, deps.embedder, k=deps.evidence_per_query, reranker=deps.reranker, **filters
                )
                if deps.reranker is not None:
                    hits = [h for h in hits if h.relevance is not None and h.relevance >= deps.min_relevance]
                per_query.append(sorted(hits, key=lambda h: -_hit_key(h)))
        hits = select_diverse_evidence(per_query, deps.max_evidence)
        evidence = [
            EvidenceItem(
                label=f"E{i}",
                review_id=h.review_id,
                product_id=h.product_id,
                product_name=h.product_name,
                rating=h.rating,
                review_date=h.review_date.date().isoformat(),
                excerpt=h.excerpt,
                relevance=h.relevance,
                translated=h.excerpt_en is not None,
            ).model_dump()
            for i, h in enumerate(hits, start=1)
        ]
        return {"stats": stats.model_dump(), "evidence": evidence}

    def route_after_retrieve(state: InvestigationState) -> Literal["analyze", "insufficient"]:
        return "analyze" if state["evidence"] else "insufficient"

    def insufficient(state: InvestigationState) -> dict:
        stats = state["stats"]
        analysis = AnalysisResult(
            summary=(
                "No reviews in scope matched this question closely enough to support an answer. "
                f"{stats['reviews_in_scope']} analysed reviews were in scope."
            ),
            findings=[],
            uncertainty="Absence of matching reviews is not evidence that the issue does not exist.",
            recommended_action=None,
        )
        return {"analysis": analysis.model_dump(), "verification": {}, "status": "insufficient_evidence"}

    def analyze(state: InvestigationState) -> dict:
        evidence = [EvidenceItem(**e) for e in state["evidence"]]
        result = deps.analyst(state["question"], ScopeStats(**state["stats"]), evidence)
        return {"analysis": result.model_dump()}

    def verify(state: InvestigationState) -> dict:
        verified, report = verify_analysis(
            AnalysisResult(**state["analysis"]),
            [EvidenceItem(**e) for e in state["evidence"]],
            ScopeStats(**state["stats"]),
        )
        return {"analysis": verified.model_dump(), "verification": report}

    def route_after_verify(state: InvestigationState) -> Literal["propose", "finalize"]:
        return "propose" if state["analysis"].get("recommended_action") else "finalize"

    def propose(state: InvestigationState) -> dict:
        ws, inv = state["workspace_id"], state["investigation_id"]
        rec = state["analysis"]["recommended_action"]
        labels = {e["label"]: e["review_id"] for e in state["evidence"]}
        action_id = f"{inv}-A1"
        with session_scope(deps.engine) as s:
            actions.propose_action(
                s,
                workspace_id=ws,
                action_id=action_id,
                actor=ACTOR,
                investigation_id=inv,
                title=rec["title"][:300],
                description=rec["description"],
                department=rec["department"][:100],
                priority=rec["priority"],
                next_step=rec["next_step"],
                evidence_review_ids=[labels[lbl] for lbl in rec["evidence"]],
            )
            row = s.get(Investigation, (ws, inv))
            row.status = "awaiting_approval"
        return {"action_id": action_id, "status": "awaiting_approval"}

    def approval(state: InvestigationState) -> dict:
        rec = state["analysis"]["recommended_action"]
        labels = {e["label"]: e for e in state["evidence"]}
        raw = interrupt(
            {
                "type": "action_approval",
                "investigation_id": state["investigation_id"],
                "action_id": state["action_id"],
                "action": rec,
                "evidence": [labels[lbl] for lbl in rec["evidence"]],
                "summary": state["analysis"]["summary"],
            }
        )
        decision = ApprovalDecision.model_validate(raw)
        return {"decision": decision.model_dump()}

    def apply(state: InvestigationState) -> dict:
        d = ApprovalDecision(**state["decision"])
        ws = state["workspace_id"]
        with session_scope(deps.engine) as s:
            action = actions.get_action(s, ws, state["action_id"])
            target = "approved" if d.decision == "approve" else "rejected"
            if action.status != target:  # idempotent on re-run
                actions.transition(
                    s,
                    ws,
                    state["action_id"],
                    target,
                    actor=d.reviewer,
                    notes=d.notes,
                    event_type=d.decision + "d",
                )
        return {"status": "completed"}

    def finalize(state: InvestigationState) -> dict:
        status = state.get("status") if state.get("status") in {"insufficient_evidence"} else "completed"
        result = {
            k: state.get(k)
            for k in ("plan", "scope", "stats", "evidence", "analysis", "verification", "action_id", "decision")
        }
        with session_scope(deps.engine) as s:
            row = s.get(Investigation, (state["workspace_id"], state["investigation_id"]))
            row.status = status
            row.scope = state.get("scope") or {}
            row.result = result
            row.evidence_review_ids = [e["review_id"] for e in state.get("evidence") or []]
        return {"status": status}

    llm_retry = RetryPolicy(max_attempts=3, initial_interval=1.0, retry_on=is_transient_llm_error)
    g = StateGraph(InvestigationState)
    g.add_node("start", start)
    g.add_node("plan", plan, retry_policy=llm_retry)
    g.add_node("retrieve", retrieve)
    g.add_node("insufficient", insufficient)
    g.add_node("analyze", analyze, retry_policy=llm_retry)
    g.add_node("verify", verify)
    g.add_node("propose", propose)
    g.add_node("approval", approval)
    g.add_node("apply", apply)
    g.add_node("finalize", finalize)

    g.add_edge(START, "start")
    g.add_edge("start", "plan")
    g.add_edge("plan", "retrieve")
    g.add_conditional_edges("retrieve", route_after_retrieve)
    g.add_edge("insufficient", "finalize")
    g.add_edge("analyze", "verify")
    g.add_conditional_edges("verify", route_after_verify)
    g.add_edge("propose", "approval")
    g.add_edge("approval", "apply")
    g.add_edge("apply", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
