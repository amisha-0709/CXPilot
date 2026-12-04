"""Run, pause and resume investigations.

Each investigation is a LangGraph thread whose checkpoints live in Postgres
(``langgraph-checkpoint-postgres``). The thread id embeds the workspace id, and
resuming checks it, so one workspace cannot resume another's investigation.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from sqlalchemy.engine import make_url

from backend.agents.graph import InvestigationDeps, build_graph
from backend.agents.schemas import ApprovalDecision, InvestigationScope
from backend.database.models import Investigation
from backend.database.session import session_scope


@dataclass
class InvestigationOutcome:
    investigation_id: str
    status: str  # running | awaiting_approval | completed | insufficient_evidence | failed
    state: dict[str, Any]
    pending_approval: dict[str, Any] | None = None
    error: str | None = None


def libpq_url(sqlalchemy_url: str) -> str:
    """postgresql+psycopg://... -> postgresql://... for psycopg / PostgresSaver."""
    return make_url(sqlalchemy_url).set(drivername="postgresql").render_as_string(hide_password=False)


@contextmanager
def postgres_checkpointer(database_url: str) -> Iterator[PostgresSaver]:
    with PostgresSaver.from_conn_string(libpq_url(database_url)) as saver:
        saver.setup()  # idempotent: creates LangGraph's checkpoint tables if missing
        yield saver


def _thread(workspace_id: str, investigation_id: str) -> dict:
    return {"configurable": {"thread_id": f"{workspace_id}:{investigation_id}"}}


def _outcome(graph, config: dict, investigation_id: str) -> InvestigationOutcome:
    snapshot = graph.get_state(config)
    state = dict(snapshot.values)
    pending = snapshot.interrupts[0].value if snapshot.interrupts else None
    status = "awaiting_approval" if pending else state.get("status", "running")
    return InvestigationOutcome(investigation_id, status, state, pending)


def _mark_failed(deps: InvestigationDeps, workspace_id: str, investigation_id: str, error: str) -> None:
    with session_scope(deps.engine) as s:
        row = s.get(Investigation, (workspace_id, investigation_id))
        if row is not None:
            row.status = "failed"
            row.result = {**(row.result or {}), "error": error}


def start_investigation(
    deps: InvestigationDeps,
    checkpointer,
    *,
    workspace_id: str,
    question: str,
    scope: InvestigationScope | None = None,
    investigation_id: str | None = None,
    signal: dict | None = None,
) -> InvestigationOutcome:
    investigation_id = investigation_id or f"INV-{uuid.uuid4().hex[:10]}"
    graph = build_graph(deps, checkpointer)
    config = _thread(workspace_id, investigation_id)
    initial = {
        "workspace_id": workspace_id,
        "investigation_id": investigation_id,
        "question": question,
        "scope_override": scope.model_dump(mode="json", exclude_unset=True) if scope else None,
        "signal": signal,
    }
    try:
        graph.invoke(initial, config)
    except Exception as exc:  # after node-level retries
        _mark_failed(deps, workspace_id, investigation_id, f"{type(exc).__name__}: {exc}")
        return InvestigationOutcome(investigation_id, "failed", {}, error=str(exc))
    return _outcome(graph, config, investigation_id)


def resume_investigation(
    deps: InvestigationDeps,
    checkpointer,
    *,
    workspace_id: str,
    investigation_id: str,
    decision: ApprovalDecision,
) -> InvestigationOutcome:
    graph = build_graph(deps, checkpointer)
    config = _thread(workspace_id, investigation_id)
    snapshot = graph.get_state(config)
    if not snapshot.values or snapshot.values.get("workspace_id") != workspace_id:
        raise KeyError(f"investigation {investigation_id} not found in workspace {workspace_id}")
    if not snapshot.interrupts:
        raise ValueError(f"investigation {investigation_id} is not awaiting approval")
    try:
        graph.invoke(Command(resume=decision.model_dump()), config)
    except Exception as exc:
        _mark_failed(deps, workspace_id, investigation_id, f"{type(exc).__name__}: {exc}")
        return InvestigationOutcome(investigation_id, "failed", {}, error=str(exc))
    return _outcome(graph, config, investigation_id)


def get_investigation(deps: InvestigationDeps, checkpointer, workspace_id: str, investigation_id: str) -> InvestigationOutcome:
    graph = build_graph(deps, checkpointer)
    config = _thread(workspace_id, investigation_id)
    if graph.get_state(config).values.get("workspace_id") != workspace_id:
        raise KeyError(f"investigation {investigation_id} not found in workspace {workspace_id}")
    return _outcome(graph, config, investigation_id)
