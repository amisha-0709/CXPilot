"""CXPilot HTTP API (FastAPI). Used by the Streamlit UI and by n8n / Make workflows.

    uvicorn backend.api.main:app --reload

Every route is scoped to a workspace (``/workspaces/{ws}/...``). When
CXPILOT_API_KEY is set, requests must send it in the ``X-API-Key`` header.
Investigations run in the background: POST returns an id at once and the
client polls GET until the status is ``awaiting_approval`` or final.
"""

from __future__ import annotations

import hmac
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from backend.agents.schemas import ApprovalDecision, InvestigationScope
from backend.api.services import Services, default_services
from backend.config.settings import get_settings
from backend.database.models import (
    Action,
    Alert,
    Investigation,
    LaunchReport,
    ProductRecord,
    ReviewRecord,
    TopicMention,
    Workspace,
)
from backend.database.session import session_scope
from backend.intelligence.aspects import TOPIC_BY_KEY, TOPICS
from backend.services import actions as action_service
from backend.services import alerts as alert_service
from backend.services import launch_pulse, review_store
from backend.services.escalation import EscalationRules, overdue_report
from backend.services.ingest import ingest_records
from backend.services.topics import monthly_trend, topic_summary

# ------------------------------------------------------------------ plumbing


def services(request: Request) -> Services:
    return request.app.state.services


def db(svc: Services = Depends(services)):
    with session_scope(svc.engine) as s:
        yield s


# "function": commit before the answer is sent. FastAPI's default commits after it, so a client could be told
# "saved" and then read the old state, or never hear that the commit failed.
DB = Depends(db, scope="function")


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    expected = get_settings().cxpilot_api_key
    if expected and not (x_api_key and hmac.compare_digest(x_api_key, expected)):
        raise HTTPException(401, "missing or invalid X-API-Key")


def workspace(ws: str, session: Session = DB) -> str:
    if session.get(Workspace, ws) is None:
        raise HTTPException(404, f"workspace {ws} not found")
    return ws


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, (date, datetime)) else v


def _row(obj, *fields: str) -> dict:
    return {f: _iso(getattr(obj, f)) for f in fields}


REVIEW_FIELDS = ("review_id", "product_id", "product_name", "rating", "review_date", "review_title", "review_text_clean")
ALERT_FIELDS = (
    "alert_id", "as_of", "scope_type", "scope_id", "scope_label", "topic", "recent_from", "baseline_from",
    "recent_reviews", "recent_mentions", "baseline_reviews", "baseline_mentions", "recent_rate", "baseline_rate",
    "rate_ratio", "p_value", "q_value", "tests_in_run", "test", "tagger_version", "last_significant_as_of", "status", "investigation_id",
    "evidence_review_ids", "created_at",
)
ACTION_FIELDS = (
    "action_id", "investigation_id", "title", "description", "department", "suggested_owner", "priority",
    "next_step", "status", "due_date", "evidence_review_ids", "resolution_notes", "created_at", "updated_at",
)
REPORT_FIELDS = (
    "report_id", "product_id", "product_label", "category", "launch_date", "launch_date_source", "window_end",
    "days_covered", "status", "summary", "metrics", "peer_product_ids", "rules", "tagger_version", "investigation_id",
    "created_at",
)


def _reviews(session: Session, ws: str, ids: list[str]) -> list[dict]:
    by_id = {r.review_id: r for r in review_store.get_reviews(session, ws, ids)}
    return [{**_row(by_id[i], *REVIEW_FIELDS), "translated": by_id[i].translated_by is not None} for i in ids if i in by_id]


# ------------------------------------------------------------------ app


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not hasattr(app.state, "services"):
        app.state.services = default_services()
    yield


app = FastAPI(title="CXPilot API", version="0.1.0", lifespan=lifespan)
api = APIRouter(prefix="/workspaces/{ws}", dependencies=[Depends(require_api_key)])


@app.get("/health")
def health() -> dict:
    s = get_settings()
    return {"status": "ok", "llm_enabled": s.llm_enabled, "public_demo": s.cxpilot_env == "demo"}


@app.get("/workspaces", dependencies=[Depends(require_api_key)])
def list_workspaces(session: Session = DB) -> list[dict]:
    return [_row(w, "workspace_id", "name") for w in session.scalars(select(Workspace).order_by(Workspace.workspace_id))]


@app.get("/topics", dependencies=[Depends(require_api_key)])
def list_topics() -> list[dict]:
    return [{"key": t.key, "label": t.label, "description": t.description} for t in TOPICS]


# ------------------------------------------------------------------ overview & catalogue


@api.get("/overview")
def overview(ws: str = Depends(workspace), session: Session = DB) -> dict:
    count = lambda model, *conds: session.scalar(select(func.count()).select_from(model).where(model.workspace_id == ws, *conds))  # noqa: E731
    first, last = session.execute(
        select(func.min(ReviewRecord.review_date), func.max(ReviewRecord.review_date)).where(ReviewRecord.workspace_id == ws)
    ).one()
    today = datetime.now(timezone.utc).date()
    return {
        "workspace_id": ws,
        "products": count(ProductRecord),
        "reviews": count(ReviewRecord),
        "reviews_english": count(ReviewRecord, ReviewRecord.language == "en"),
        "reviews_translated": count(ReviewRecord, ReviewRecord.translated_by.is_not(None)),
        "reviews_first": _iso(first),
        "reviews_last": _iso(last),
        "tagged_mentions": count(TopicMention),
        "alerts_open": count(Alert, Alert.status == "open"),
        "alerts_investigating": count(Alert, Alert.status == "investigating"),
        "investigations": count(Investigation),
        "investigations_awaiting_approval": count(Investigation, Investigation.status == "awaiting_approval"),
        "actions_pending_approval": count(Action, Action.status == "pending_approval"),
        "actions_open": count(Action, Action.status.in_(("approved", "assigned", "in_progress", "reopened"))),
        "actions_overdue": count(
            Action, Action.status.in_(("approved", "assigned", "in_progress", "reopened")), Action.due_date < today
        ),
        "launch_reports": count(LaunchReport),
    }


@api.get("/products")
def products(ws: str = Depends(workspace), category: str | None = None, session: Session = DB) -> list[dict]:
    q = select(ProductRecord).where(ProductRecord.workspace_id == ws)
    if category:
        q = q.where(ProductRecord.product_category == category)
    rows = session.scalars(q.order_by(ProductRecord.product_category, ProductRecord.product_name))
    return [_row(p, "product_id", "product_name", "brand", "product_category", "first_available_date", "source") for p in rows]


@api.get("/reviews/search")
def search(
    q: str,
    ws: str = Depends(workspace),
    product_id: str | None = None,
    category: str | None = None,
    k: int = Query(10, le=50),
    session: Session = DB,
    svc: Services = Depends(services),
) -> list[dict]:
    hits = review_store.search_reviews(
        session, ws, q, svc.get("embedder"), product_ids=[product_id] if product_id else None,
        product_category=category, k=k, reranker=svc.get("reranker"),
    )
    return [
        {"review_id": h.review_id, "product_name": h.product_name, "rating": h.rating, "review_date": _iso(h.review_date),
         "excerpt": h.excerpt, "relevance": h.relevance, "translated": h.excerpt_en is not None}
        for h in hits
    ]


# ------------------------------------------------------------------ topics & trends


def _scope(product_id: str | None, category: str | None, date_from: date | None, date_to: date | None) -> dict:
    return {"product_ids": [product_id] if product_id else None, "category": category, "date_from": date_from, "date_to": date_to}


@api.get("/topics/summary")
def topics_summary(
    ws: str = Depends(workspace), product_id: str | None = None, category: str | None = None,
    date_from: date | None = None, date_to: date | None = None, session: Session = DB,
) -> dict:
    rows = topic_summary(session, ws, **_scope(product_id, category, date_from, date_to))
    total = rows[0].total_reviews if rows else 0
    return {
        "total_reviews": total,
        "topics": [{"topic": r.topic, "label": TOPIC_BY_KEY[r.topic].label, "reviews": r.reviews, "rate": r.rate} for r in rows],
    }


@api.get("/topics/{topic}/trend")
def topic_trend(
    topic: str, ws: str = Depends(workspace), product_id: str | None = None, category: str | None = None,
    date_from: date | None = None, date_to: date | None = None, session: Session = DB,
) -> list[dict]:
    if topic not in TOPIC_BY_KEY:
        raise HTTPException(404, f"unknown topic {topic}")
    points = monthly_trend(session, ws, topic, **_scope(product_id, category, date_from, date_to))
    return [{"month": p.month.isoformat(), "reviews": p.reviews, "mentions": p.mentions, "rate": p.rate} for p in points]


# ------------------------------------------------------------------ alerts


class AlertRunRequest(BaseModel):
    as_of: date
    recent_months: int = 3
    baseline_months: int = 12


@api.post("/alerts/run")
def alerts_run(body: AlertRunRequest, ws: str = Depends(workspace), session: Session = DB, svc: Services = Depends(services)) -> dict:
    rules = alert_service.AlertRules(recent_months=body.recent_months, baseline_months=body.baseline_months)
    r = alert_service.run_alerts(session, ws, body.as_of, tagger_version=svc.get("tagger").version, rules=rules)
    return {
        "as_of": r.as_of.isoformat(), "recent_from": r.recent_from.isoformat(), "baseline_from": r.baseline_from.isoformat(),
        "pairs_tested": r.pairs_tested, "pairs_insufficient_data": r.pairs_insufficient_data,
        "new_alerts": [_row(a, *ALERT_FIELDS) for a in r.alerts], "continuing": [list(c) for c in r.continuing],
    }


@api.get("/alerts")
def alerts_list(
    ws: str = Depends(workspace), status: str | None = None, as_of: date | None = None,
    created_since: datetime | None = None, session: Session = DB,
) -> list[dict]:
    """``created_since`` lets a scheduled digest fetch only alerts it has not reported yet."""
    alerts = alert_service.list_alerts(session, ws, status=status, as_of=as_of)
    if created_since:
        since = created_since if created_since.tzinfo else created_since.replace(tzinfo=timezone.utc)
        alerts = [a for a in alerts if a.created_at >= since]
    return [{**_row(a, *ALERT_FIELDS), "topic_label": TOPIC_BY_KEY[a.topic].label} for a in alerts]


def _alert(session: Session, ws: str, alert_id: str) -> Alert:
    a = session.get(Alert, (ws, alert_id))
    if a is None:
        raise HTTPException(404, f"alert {alert_id} not found")
    return a


@api.get("/alerts/{alert_id}")
def alert_get(alert_id: str, ws: str = Depends(workspace), session: Session = DB) -> dict:
    a = _alert(session, ws, alert_id)
    return {**_row(a, *ALERT_FIELDS), "topic_label": TOPIC_BY_KEY[a.topic].label, "evidence": _reviews(session, ws, a.evidence_review_ids)}


class StatusChange(BaseModel):
    status: Literal["open", "dismissed", "resolved"]


@api.post("/alerts/{alert_id}/status")
def alert_status(alert_id: str, body: StatusChange, ws: str = Depends(workspace), session: Session = DB) -> dict:
    _alert(session, ws, alert_id)
    return _row(alert_service.set_status(session, ws, alert_id, body.status), *ALERT_FIELDS)


# ------------------------------------------------------------------ investigations


def _run_investigation(
    svc: Services, ws: str, investigation_id: str, question: str, scope: InvestigationScope | None, signal: dict | None = None
) -> None:
    from backend.agents.investigation import postgres_checkpointer, start_investigation

    with postgres_checkpointer(svc.database_url) as cp:
        start_investigation(svc.investigation_deps(), cp, workspace_id=ws, question=question, scope=scope,
                            investigation_id=investigation_id, signal=signal)


def _queue_investigation(
    bg: BackgroundTasks, svc: Services, session: Session, ws: str, question: str, scope: InvestigationScope | None,
    on_queued=None, signal: dict | None = None,
) -> str:
    if not get_settings().llm_enabled:
        raise HTTPException(
            503, "New investigations are turned off on this deployment (no LLM key configured). "
            "Stored investigations can still be opened and approved."
        )
    investigation_id = f"INV-{uuid.uuid4().hex[:10]}"
    # Row created now so the id is visible immediately; the graph's start node updates it.
    session.execute(
        pg_insert(Investigation)
        .values(workspace_id=ws, investigation_id=investigation_id, question=question,
                scope=scope.model_dump(mode="json") if scope else {}, status="running", result={}, evidence_review_ids=[])
        .on_conflict_do_nothing()
    )
    if on_queued:
        on_queued(investigation_id)
    # Commit before the background run starts: it writes the same rows from its own sessions.
    session.commit()
    bg.add_task(_run_investigation, svc, ws, investigation_id, question, scope, signal)
    return investigation_id


class InvestigationRequest(BaseModel):
    question: str = Field(min_length=5, max_length=1000)
    scope: InvestigationScope | None = None


@api.post("/investigations", status_code=202)
def investigation_start(
    body: InvestigationRequest, bg: BackgroundTasks, ws: str = Depends(workspace),
    session: Session = DB, svc: Services = Depends(services),
) -> dict:
    return {"investigation_id": _queue_investigation(bg, svc, session, ws, body.question, body.scope), "status": "running"}


@api.post("/alerts/{alert_id}/investigate", status_code=202)
def alert_investigate(
    alert_id: str, bg: BackgroundTasks, ws: str = Depends(workspace), session: Session = DB, svc: Services = Depends(services)
) -> dict:
    a = _alert(session, ws, alert_id)
    if a.investigation_id:
        raise HTTPException(409, f"alert already has investigation {a.investigation_id}")
    question, scope = alert_service.investigation_request(a)
    inv = _queue_investigation(
        bg, svc, session, ws, question, scope,
        on_queued=lambda i: alert_service.set_status(session, ws, alert_id, "investigating", investigation_id=i),
        signal=alert_service.investigation_signal(a),
    )
    return {"investigation_id": inv, "status": "running"}


INVESTIGATION_FIELDS = ("investigation_id", "question", "scope", "status", "model", "created_at", "updated_at")


@api.get("/investigations")
def investigations_list(ws: str = Depends(workspace), status: str | None = None, session: Session = DB) -> list[dict]:
    q = select(Investigation).where(Investigation.workspace_id == ws)
    if status:
        q = q.where(Investigation.status == status)
    return [_row(i, *INVESTIGATION_FIELDS) for i in session.scalars(q.order_by(Investigation.created_at.desc()))]


@api.get("/investigations/{investigation_id}")
def investigation_get(investigation_id: str, ws: str = Depends(workspace), session: Session = DB, svc: Services = Depends(services)) -> dict:
    row = session.get(Investigation, (ws, investigation_id))
    if row is None:
        raise HTTPException(404, f"investigation {investigation_id} not found")
    out = _row(row, *INVESTIGATION_FIELDS)
    if row.status in ("running", "failed"):
        return {**out, "error": (row.result or {}).get("error")}
    from backend.agents.investigation import get_investigation, postgres_checkpointer

    with postgres_checkpointer(svc.database_url) as cp:
        o = get_investigation(svc.investigation_deps(), cp, ws, investigation_id)
    keys = ("plan", "scope", "stats", "evidence", "analysis", "verification", "action_id", "decision")
    return {**out, "status": o.status, "pending_approval": o.pending_approval, **{k: o.state.get(k) for k in keys}}


@api.post("/investigations/{investigation_id}/decision")
def investigation_decide(
    investigation_id: str, body: ApprovalDecision, ws: str = Depends(workspace),
    session: Session = DB, svc: Services = Depends(services),
) -> dict:
    from backend.agents.investigation import postgres_checkpointer, resume_investigation

    if session.get(Investigation, (ws, investigation_id)) is None:
        raise HTTPException(404, f"investigation {investigation_id} not found")
    with postgres_checkpointer(svc.database_url) as cp:
        try:
            o = resume_investigation(svc.investigation_deps(), cp, workspace_id=ws, investigation_id=investigation_id, decision=body)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    return {"investigation_id": investigation_id, "status": o.status, "action_id": o.state.get("action_id"), "error": o.error}


# ------------------------------------------------------------------ actions


@api.get("/actions")
def actions_list(
    ws: str = Depends(workspace), status: str | None = None, overdue: bool = False, session: Session = DB
) -> list[dict]:
    q = select(Action).where(Action.workspace_id == ws)
    if status:
        q = q.where(Action.status.in_(status.split(",")))
    if overdue:
        q = q.where(Action.status.in_(("approved", "assigned", "in_progress", "reopened")),
                    Action.due_date < datetime.now(timezone.utc).date())
    return [_row(a, *ACTION_FIELDS) for a in session.scalars(q.order_by(Action.created_at.desc()))]


@api.get("/actions/overdue-report")
def actions_overdue_report(
    ws: str = Depends(workspace), escalate_after_days: int = Query(7, ge=1), today: date | None = None,
    session: Session = DB,
) -> dict:
    """Overdue actions with reminder/escalation level and whether to notify now (see services/escalation.py)."""
    items = overdue_report(session, ws, today=today, rules=EscalationRules(escalate_after_days=escalate_after_days))
    return {"workspace_id": ws, "generated_at": datetime.now(timezone.utc).isoformat(), "count": len(items),
            "to_notify": sum(i["notify"] for i in items), "items": items}


class ActionEventIn(BaseModel):
    event_type: Literal["reminder_sent", "escalated", "comment"]
    actor: str = Field(min_length=1, max_length=200)
    notes: str | None = Field(None, max_length=2000)


@api.post("/actions/{action_id}/events", status_code=201)
def action_event(action_id: str, body: ActionEventIn, ws: str = Depends(workspace), session: Session = DB) -> dict:
    """Log a notification or comment in the action's audit trail (used by n8n after sending)."""
    try:
        action_service.record_event(session, ws, action_id, body.event_type, actor=body.actor, notes=body.notes)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"action_id": action_id, "event_type": body.event_type}


@api.get("/actions/{action_id}")
def action_get(action_id: str, ws: str = Depends(workspace), session: Session = DB) -> dict:
    try:
        a = action_service.get_action(session, ws, action_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    history = [
        _row(e, "event_type", "from_status", "to_status", "actor", "notes", "created_at")
        for e in action_service.history(session, ws, action_id)
    ]
    return {**_row(a, *ACTION_FIELDS), "allowed_next": sorted(action_service.allowed_next(session, a)),
            "history": history, "evidence": _reviews(session, ws, a.evidence_review_ids)}


class ActionUpdate(BaseModel):
    to_status: str | None = None
    actor: str = Field(min_length=1, max_length=200)
    notes: str | None = None
    suggested_owner: str | None = None
    due_date: date | None = None


@api.post("/actions/{action_id}")
def action_update(action_id: str, body: ActionUpdate, ws: str = Depends(workspace), session: Session = DB) -> dict:
    """Change status (validated, audited) and/or owner and due date. Approving or
    rejecting a proposed action goes through its investigation's decision endpoint, so the graph records it."""
    try:
        a = action_service.get_action(session, ws, action_id)
        if body.to_status and action_service.waits_for_investigation(session, a):
            raise HTTPException(409, f"approve or reject this action through investigation {a.investigation_id}")
        if body.suggested_owner is not None or body.due_date is not None:
            changes = []
            if body.suggested_owner is not None:
                changes.append(f"owner: {a.suggested_owner} -> {body.suggested_owner}")
                a.suggested_owner = body.suggested_owner
            if body.due_date is not None:
                changes.append(f"due: {a.due_date} -> {body.due_date}")
                a.due_date = body.due_date
            action_service.record_event(session, ws, action_id, "updated", actor=body.actor, notes="; ".join(changes))
        if body.to_status:
            a = action_service.transition(session, ws, action_id, body.to_status, actor=body.actor, notes=body.notes)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    except action_service.InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    return action_get(action_id, ws, session)


# ------------------------------------------------------------------ launch pulse


@api.get("/launch-pulse/candidates")
def pulse_candidates(ws: str = Depends(workspace), days: int = 90, session: Session = DB) -> list[dict]:
    return [{**c, "launch_date": c["launch_date"].isoformat()} for c in launch_pulse.launch_candidates(session, ws, launch_pulse.PulseRules(days=days))]


class PulseRequest(BaseModel):
    product_id: str
    days: int = Field(90, ge=7, le=365)
    as_of: date | None = None


@api.post("/launch-pulse")
def pulse_build(body: PulseRequest, ws: str = Depends(workspace), session: Session = DB, svc: Services = Depends(services)) -> dict:
    try:
        r = launch_pulse.build_report(session, ws, body.product_id, as_of=body.as_of,
                                      rules=launch_pulse.PulseRules(days=body.days), tagger_version=svc.get("tagger").version)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _row(r, *REPORT_FIELDS)


@api.get("/launch-pulse")
def pulse_list(ws: str = Depends(workspace), session: Session = DB) -> list[dict]:
    rows = session.scalars(select(LaunchReport).where(LaunchReport.workspace_id == ws).order_by(LaunchReport.created_at.desc()))
    return [_row(r, "report_id", "product_id", "product_label", "category", "launch_date", "days_covered", "status", "summary") for r in rows]


@api.get("/launch-pulse/{report_id}")
def pulse_get(report_id: str, ws: str = Depends(workspace), session: Session = DB) -> dict:
    r = session.get(LaunchReport, (ws, report_id))
    if r is None:
        raise HTTPException(404, f"report {report_id} not found")
    out = _row(r, *REPORT_FIELDS)
    for m in out["metrics"]:
        if m.get("evidence_review_ids"):
            m["evidence"] = _reviews(session, ws, m["evidence_review_ids"])
    return out


class PulseInvestigateRequest(BaseModel):
    topic: str


@api.post("/launch-pulse/{report_id}/investigate", status_code=202)
def pulse_investigate(
    report_id: str, body: PulseInvestigateRequest, bg: BackgroundTasks, ws: str = Depends(workspace),
    session: Session = DB, svc: Services = Depends(services),
) -> dict:
    r = session.get(LaunchReport, (ws, report_id))
    if r is None:
        raise HTTPException(404, f"report {report_id} not found")
    if body.topic not in TOPIC_BY_KEY:
        raise HTTPException(422, f"unknown topic {body.topic}")
    question, scope = launch_pulse.investigation_request(r, body.topic)
    inv = _queue_investigation(
        bg, svc, session, ws, question, scope, on_queued=lambda i: setattr(r, "investigation_id", i),
        signal=launch_pulse.investigation_signal(r, body.topic),
    )
    return {"investigation_id": inv, "status": "running"}


# ------------------------------------------------------------------ imports


def _translator(svc: Services):
    """Loaded before anything is stored, so a failed start leaves no half-finished import."""
    try:
        return svc.get("translator")
    except Exception as exc:  # not installed, no download, damaged file, too little memory
        logging.getLogger(__name__).exception("the translation model could not be loaded")
        raise HTTPException(503, "Nothing was imported: TRANSLATE_HINDI is on, but the translation model could not be loaded. "
                                 "See \"Hindi reviews\" in docs/deployment.md, or turn the setting off.") from exc


class MockSyncRequest(BaseModel):
    since: date = date(2024, 1, 1)
    until: date = date(2025, 9, 1)
    seed: int = 42


@api.post("/connectors/mock/sync")
def mock_sync(ws: str, body: MockSyncRequest, svc: Services = Depends(services)) -> dict:
    """Load synthetic reviews with planted defects from the mock connector (clearly labelled source "mock")."""
    from backend.connectors.mock import MockConnector

    batch_id = f"mock-{body.since}-{body.until}-{body.seed}"
    b = MockConnector(seed=body.seed).fetch(ws, since=body.since, until=body.until, import_batch_id=batch_id)
    res = ingest_records(svc.engine, ws, import_batch_id=batch_id, source=b.source, dataset_id="mock",
                         products=b.products, reviews=b.reviews, embedder=svc.get("embedder"), tagger=svc.get("tagger"), translator=_translator(svc),
                         summary={"planted": b.notes["planted"]})
    return {**res, "reviews_generated": len(b.reviews), "products": len(b.products), "planted": b.notes["planted"]}


class JudgeMeSyncRequest(BaseModel):
    shop_domain: str
    api_token: SecretStr  # used for this request only: never stored or logged
    category: str | None = None
    brand: str | None = None
    since: date | None = None
    until: date | None = None


@api.post("/connectors/judgeme/sync")
def judgeme_sync(ws: str, body: JudgeMeSyncRequest, svc: Services = Depends(services)) -> dict:
    """Import a store's own Judge.me reviews. Creates the workspace if needed; repeat it to pick up
    new reviews (existing ones are never overwritten)."""
    from backend.connectors.judgeme import JudgeMeConnector, JudgeMeError, JudgeMeInputError

    batch_id = f"judgeme-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    since, until = body.since or date(2000, 1, 1), body.until or datetime.now(timezone.utc).date()
    if since > until:
        raise HTTPException(422, "since must not be after until")
    try:
        connector = JudgeMeConnector(body.shop_domain, body.api_token.get_secret_value(),
                                     category=body.category, brand=body.brand)
        b = connector.fetch(ws, since=since, until=until, import_batch_id=batch_id)
    except JudgeMeInputError as exc:
        raise HTTPException(422, str(exc)) from exc
    except JudgeMeError as exc:
        raise HTTPException(502, str(exc)) from exc
    counts = {k: b.notes[k] for k in ("received", "outside_dates", "not_published", "non_english")}
    counts["rejected_count"] = len(b.notes["rejected"])
    res = ingest_records(svc.engine, ws, import_batch_id=batch_id, source=b.source, dataset_id=connector.shop_domain,
                         products=b.products, reviews=b.reviews, embedder=svc.get("embedder"), tagger=svc.get("tagger"), translator=_translator(svc),
                         summary={**counts, "since": since.isoformat(), "until": until.isoformat()})
    return {**res, **counts, "products": len(b.products), "rejected": b.notes["rejected"][:100]}


@api.post("/imports/csv")
def import_csv(
    ws: str,
    file: UploadFile = File(...),
    default_category: str | None = Form(None),
    svc: Services = Depends(services),
) -> dict:
    """Import a review export. Creates the workspace if needed, then cleans, detects language,
    loads (existing reviews are never overwritten), embeds and tags the new reviews."""
    from backend.ingestion.csv_import import CSVImportError, parse_csv

    data = file.file.read()
    batch_id = f"csv-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:6]}"
    try:
        parsed = parse_csv(data, workspace_id=ws, import_batch_id=batch_id, default_category=default_category)
    except CSVImportError as exc:
        raise HTTPException(422, str(exc)) from exc
    res = ingest_records(
        svc.engine, ws, import_batch_id=batch_id, source="csv", dataset_id=file.filename,
        products=parsed.products, reviews=parsed.reviews, embedder=svc.get("embedder"), tagger=svc.get("tagger"), translator=_translator(svc),
        summary={"filename": file.filename, "column_map": parsed.column_map, "rejected": len(parsed.rejected)},
    )
    inserted, skipped, embedded, mentions = res["inserted"], res["skipped_existing"], res["embedded"], res["topic_mentions"]
    return {
        "import_batch_id": batch_id, "rows_in_file": len(parsed.reviews) + len(parsed.rejected),
        "inserted": inserted, "skipped_existing": skipped, "rejected": parsed.rejected[:100],
        "rejected_count": len(parsed.rejected), "products": len(parsed.products), "embedded": embedded,
        "topic_mentions": mentions, "column_map": parsed.column_map,
        "non_english": sum(r["language"] != "en" for r in parsed.reviews),
        "translated": res["translated"], "not_analysed": res["not_analysed"],
    }


app.include_router(api)
