"""Overdue-action report for reminder and escalation workflows (n8n).

The rules live here, not in the workflow, so they are tested and the same for
every automation tool:

- An action is overdue when it is open (approved, assigned, in_progress or
  reopened) and its due date is before today.
- Level ``reminder`` until it is ``escalate_after_days`` days overdue, then
  ``escalation``.
- ``notify`` is true unless a notification of the same level was already
  logged in the last ``cooldown_hours``, so a workflow that runs more often
  than planned does not spam people.

Workflows log what they sent with ``record_event`` (``reminder_sent`` or
``escalated``), which keeps every notification in the action's audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.database.models import Action, ActionEvent

OPEN_STATUSES = ("approved", "assigned", "in_progress", "reopened")
NOTIFICATION_EVENTS = {"reminder": "reminder_sent", "escalation": "escalated"}


@dataclass(frozen=True)
class EscalationRules:
    escalate_after_days: int = 7
    cooldown_hours: int = 20  # a daily schedule always passes; a re-run the same day does not


def overdue_report(
    session: Session,
    workspace_id: str,
    *,
    today: date | None = None,
    now: datetime | None = None,
    rules: EscalationRules = EscalationRules(),
) -> list[dict]:
    now = now or datetime.now(timezone.utc)
    today = today or now.date()
    actions = session.scalars(
        select(Action)
        .where(Action.workspace_id == workspace_id, Action.status.in_(OPEN_STATUSES), Action.due_date < today)
        .order_by(Action.due_date, Action.action_id)
    ).all()
    if not actions:
        return []
    last = {
        (aid, etype): ts
        for aid, etype, ts in session.execute(
            select(ActionEvent.action_id, ActionEvent.event_type, func.max(ActionEvent.created_at))
            .where(
                ActionEvent.workspace_id == workspace_id,
                ActionEvent.action_id.in_([a.action_id for a in actions]),
                ActionEvent.event_type.in_(NOTIFICATION_EVENTS.values()),
            )
            .group_by(ActionEvent.action_id, ActionEvent.event_type)
        )
    }
    out = []
    for a in actions:
        days = (today - a.due_date).days
        level = "escalation" if days >= rules.escalate_after_days else "reminder"
        last_sent = last.get((a.action_id, NOTIFICATION_EVENTS[level]))
        notify = last_sent is None or now - last_sent >= timedelta(hours=rules.cooldown_hours)
        out.append(
            {
                "action_id": a.action_id,
                "title": a.title,
                "status": a.status,
                "priority": a.priority,
                "department": a.department,
                "owner": a.suggested_owner,
                "due_date": a.due_date.isoformat(),
                "days_overdue": days,
                "level": level,
                "notify": notify,
                "event_type": NOTIFICATION_EVENTS[level],
                "last_notified_at": last_sent.isoformat() if last_sent else None,
                "investigation_id": a.investigation_id,
            }
        )
    return out
