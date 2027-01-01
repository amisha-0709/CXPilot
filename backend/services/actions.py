"""Action records and their append-only audit trail.

Status changes go through ``transition`` so every change is validated and logged.
No function here contacts customers or external systems: CXPilot only records
internal work, and consequential steps require a human decision.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.database.models import Action, ActionEvent

# Work (assigned, in progress, resolved, reopened) is only reachable through "approved". A rejected action
# therefore cannot be reopened: a person who changes their mind approves it.
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "new": {"pending_approval", "rejected"},
    "pending_approval": {"approved", "rejected"},
    "approved": {"assigned", "in_progress", "rejected"},
    "assigned": {"in_progress", "resolved"},
    "in_progress": {"resolved"},
    "resolved": {"reopened"},
    "rejected": {"approved"},
    "reopened": {"assigned", "in_progress"},
}


class InvalidTransition(ValueError):
    pass


def allowed_next(action: Action) -> set[str]:
    """Statuses a person may set on the action itself. While it waits for approval, its investigation's
    decision is the only way on, so that the two can never disagree."""
    if action.status == "pending_approval" and action.investigation_id:
        return set()
    return ALLOWED_TRANSITIONS.get(action.status, set())


def propose_action(session: Session, *, workspace_id: str, action_id: str, actor: str, **fields) -> Action:
    """Create an action awaiting approval. Idempotent: a repeat call returns the existing action."""
    result = session.execute(
        insert(Action)
        .values(workspace_id=workspace_id, action_id=action_id, status="pending_approval", **fields)
        .on_conflict_do_nothing()
        .returning(Action.action_id)
    )
    if result.first():
        session.add(
            ActionEvent(
                workspace_id=workspace_id,
                action_id=action_id,
                event_type="proposed",
                from_status=None,
                to_status="pending_approval",
                actor=actor,
                notes=fields.get("description"),
            )
        )
        session.flush()
    return get_action(session, workspace_id, action_id)


def get_action(session: Session, workspace_id: str, action_id: str) -> Action:
    action = session.get(Action, (workspace_id, action_id))
    if action is None:
        raise KeyError(f"action {action_id} not found in workspace {workspace_id}")
    return action


def transition(
    session: Session,
    workspace_id: str,
    action_id: str,
    to_status: str,
    *,
    actor: str,
    notes: str | None = None,
    event_type: str | None = None,
) -> Action:
    action = get_action(session, workspace_id, action_id)
    if to_status not in ALLOWED_TRANSITIONS.get(action.status, set()):
        raise InvalidTransition(f"cannot move action from {action.status} to {to_status}")
    session.add(
        ActionEvent(
            workspace_id=workspace_id,
            action_id=action_id,
            event_type=event_type or "status_changed",
            from_status=action.status,
            to_status=to_status,
            actor=actor,
            notes=notes,
        )
    )
    action.status = to_status
    if to_status == "resolved" and notes:
        action.resolution_notes = notes
    session.flush()
    return action


def record_event(session: Session, workspace_id: str, action_id: str, event_type: str, *, actor: str, notes: str | None = None) -> None:
    """Log a non-status change (e.g. owner or due date) in the audit trail."""
    status = get_action(session, workspace_id, action_id).status
    session.add(
        ActionEvent(workspace_id=workspace_id, action_id=action_id, event_type=event_type,
                    from_status=status, to_status=status, actor=actor, notes=notes)
    )
    session.flush()


def history(session: Session, workspace_id: str, action_id: str) -> list[ActionEvent]:
    return list(
        session.scalars(
            select(ActionEvent)
            .where(ActionEvent.workspace_id == workspace_id, ActionEvent.action_id == action_id)
            .order_by(ActionEvent.event_id)
        )
    )
