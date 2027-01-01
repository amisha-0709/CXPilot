import pytest

from backend.services import actions, review_store


def _propose(db_session, action_id="A1"):
    review_store.ensure_workspace(db_session, "ws_act")
    return actions.propose_action(
        db_session, workspace_id="ws_act", action_id=action_id, actor="bot",
        title="Check hinge", description="Hinge cracks reported", department="Quality",
        priority="medium", next_step="Inspect returns", evidence_review_ids=["r1"],
    )


def test_propose_is_idempotent(db_session):
    first = _propose(db_session)
    again = _propose(db_session)
    assert first.status == again.status == "pending_approval"
    assert [e.event_type for e in actions.history(db_session, "ws_act", "A1")] == ["proposed"]


def test_lifecycle_with_audit_trail_and_reopen(db_session):
    _propose(db_session)
    for status, actor in [("approved", "pm"), ("assigned", "pm"), ("in_progress", "eng"), ("resolved", "eng"), ("reopened", "qa")]:
        actions.transition(db_session, "ws_act", "A1", status, actor=actor, notes=f"to {status}")
    action = actions.get_action(db_session, "ws_act", "A1")
    assert action.status == "reopened" and action.resolution_notes == "to resolved"
    trail = [(e.from_status, e.to_status, e.actor) for e in actions.history(db_session, "ws_act", "A1")]
    assert trail[-1] == ("resolved", "reopened", "qa") and len(trail) == 6


def test_invalid_transition_is_rejected_and_not_logged(db_session):
    _propose(db_session)
    with pytest.raises(actions.InvalidTransition):
        actions.transition(db_session, "ws_act", "A1", "resolved", actor="eng")
    assert len(actions.history(db_session, "ws_act", "A1")) == 1


def test_unknown_action_and_other_workspace(db_session):
    _propose(db_session)
    with pytest.raises(KeyError):
        actions.get_action(db_session, "other_ws", "A1")


def test_no_way_from_proposed_or_rejected_to_work_without_an_approval():
    """Follow every allowed status change that is not an approval: none may reach work."""
    for start in ("new", "pending_approval", "rejected"):
        reached, todo = set(), [start]
        while todo:
            for nxt in actions.ALLOWED_TRANSITIONS[todo.pop()] - {"approved"} - reached:
                reached.add(nxt)
                todo.append(nxt)
        assert not reached & {"assigned", "in_progress", "resolved", "reopened"}, (start, reached)
