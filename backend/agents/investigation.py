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
from sqlalchemy import text
from sqlalchemy.engine import make_url

from backend.agents.graph import InvestigationDeps, build_graph
from backend.agents.schemas import ApprovalDecision, InvestigationScope
from backend.database.models import Investigation
from backend.database.session import session_scope
from backend.services import actions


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


@contextmanager
def _decision_lock(deps: InvestigationDeps, thread_id: str, *, wait: bool) -> Iterator[bool]:
    """One process at a time carries out a decision on an investigation. The database frees the lock if it dies."""
    call = "pg_advisory_xact_lock" if wait else "pg_try_advisory_xact_lock"
    with deps.engine.begin() as conn:
        got = conn.scalar(text(f"SELECT {call}(hashtextextended(:id, 0))"), {"id": thread_id})
        yield wait or bool(got)


def _decided_but_unfinished(deps: InvestigationDeps, snapshot) -> bool:
    """A decision was saved, but the process stopped before it was carried out completely.

    The investigation's row tells, not ``snapshot.next``: that is also empty when the process died between
    saving a step's results and its checkpoint. The last step is what sets the row to its final status."""
    if snapshot.interrupts or not snapshot.values.get("decision"):
        return False
    with session_scope(deps.engine) as s:
        row = s.get(Investigation, (snapshot.values["workspace_id"], snapshot.values["investigation_id"]))
        return row is not None and row.status in ("running", "awaiting_approval")


def _action_moved_on(deps: InvestigationDeps, workspace_id: str, action_id: str | None) -> bool:
    """After a failed run a person may already have decided on the action itself."""
    with session_scope(deps.engine) as s:
        a = actions.get_action(s, workspace_id, action_id)
        return a.status != "pending_approval" and not actions.waits_for_investigation(s, a)


def resume_investigation(
    deps: InvestigationDeps,
    checkpointer,
    *,
    workspace_id: str,
    investigation_id: str,
    decision: ApprovalDecision,
) -> InvestigationOutcome:
    """Record a person's decision and carry it out, once. A decision saved earlier but cut short is finished first."""
    graph = build_graph(deps, checkpointer)
    config = _thread(workspace_id, investigation_id)
    with _decision_lock(deps, config["configurable"]["thread_id"], wait=True):
        snapshot = graph.get_state(config)
        if not snapshot.values or snapshot.values.get("workspace_id") != workspace_id:
            raise KeyError(f"investigation {investigation_id} not found in workspace {workspace_id}")
        unfinished = _decided_but_unfinished(deps, snapshot)
        if not (snapshot.interrupts or unfinished):
            raise ValueError(f"investigation {investigation_id} is not awaiting approval")
        if _action_moved_on(deps, workspace_id, snapshot.values.get("action_id")):
            raise ValueError("this fix was already decided on the Actions page")
        out = _carry_out(graph, config, deps, workspace_id, investigation_id,
                         None if unfinished else Command(resume=decision.model_dump()))
    if unfinished and out.status != "failed" and snapshot.values["decision"]["decision"] != decision.decision:
        raise ValueError(f"investigation {investigation_id} was already decided: {snapshot.values['decision']['decision']}")
    return out


def _carry_out(graph, config: dict, deps: InvestigationDeps, workspace_id: str, investigation_id: str,
               command: Command | None) -> InvestigationOutcome:
    try:
        # None continues from the last checkpoint. "sync" saves each step before the next one starts, so the
        # action can never be changed by a decision that was not saved.
        graph.invoke(command, config, durability="sync")
    except Exception as exc:
        _mark_failed(deps, workspace_id, investigation_id, f"{type(exc).__name__}: {exc}")
        return InvestigationOutcome(investigation_id, "failed", {}, error=str(exc))
    return _outcome(graph, config, investigation_id)


def get_investigation(deps: InvestigationDeps, checkpointer, workspace_id: str, investigation_id: str) -> InvestigationOutcome:
    graph = build_graph(deps, checkpointer)
    config = _thread(workspace_id, investigation_id)
    snapshot = graph.get_state(config)
    if snapshot.values.get("workspace_id") != workspace_id:
        raise KeyError(f"investigation {investigation_id} not found in workspace {workspace_id}")
    if _decided_but_unfinished(deps, snapshot):
        # Opening it is how a person gets here from the stuck action, so finish the saved decision now,
        # unless another process is busy with it.
        with _decision_lock(deps, config["configurable"]["thread_id"], wait=False) as mine:
            if mine and _decided_but_unfinished(deps, graph.get_state(config)) and not _action_moved_on(
                deps, workspace_id, snapshot.values.get("action_id")
            ):
                return _carry_out(graph, config, deps, workspace_id, investigation_id, None)
    return _outcome(graph, config, investigation_id)
