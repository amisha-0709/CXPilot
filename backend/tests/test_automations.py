"""Automation support: overdue escalation rules, event logging, alert digest filter, mock connector."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from backend.connectors.mock import BASE_RATES, MockConnector
from backend.database.models import Action
from backend.database.session import session_scope
from backend.services import actions as action_service
from backend.services.escalation import EscalationRules, overdue_report
from backend.services.review_store import ensure_workspace
from backend.tests.test_api import client  # noqa: F401  (module-scoped API client with fake services)

TODAY = date(2026, 6, 15)


@pytest.fixture
def overdue_ws(db_engine):
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    with session_scope(db_engine) as s:
        ensure_workspace(s, ws)
        for aid, status, due in [
            ("A-late-2", "approved", TODAY - timedelta(days=2)),
            ("A-late-9", "in_progress", TODAY - timedelta(days=9)),
            ("A-future", "assigned", TODAY + timedelta(days=3)),
            ("A-done", "resolved", TODAY - timedelta(days=30)),
            ("A-nodue", "approved", None),
        ]:
            action_service.propose_action(s, workspace_id=ws, action_id=aid, actor="test", title=aid,
                                          description="d", department="Quality", priority="high", evidence_review_ids=[])
            s.get(Action, (ws, aid)).status = status
            s.get(Action, (ws, aid)).due_date = due
    return ws


def test_overdue_levels_and_cooldown(db_engine, overdue_ws):
    now = datetime(2026, 6, 15, 8, 30, tzinfo=timezone.utc)
    with session_scope(db_engine) as s:
        items = overdue_report(s, overdue_ws, today=TODAY, now=now)
        assert [(i["action_id"], i["days_overdue"], i["level"], i["notify"]) for i in items] == [
            ("A-late-9", 9, "escalation", True),
            ("A-late-2", 2, "reminder", True),
        ]
        action_service.record_event(s, overdue_ws, "A-late-9", "escalated", actor="n8n")
    with session_scope(db_engine) as s:
        # The event was logged just now (real clock): a re-run within the cooldown does not notify again.
        items = {i["action_id"]: i for i in overdue_report(s, overdue_ws, today=TODAY)}
        assert items["A-late-9"]["notify"] is False and items["A-late-9"]["last_notified_at"]
        assert items["A-late-2"]["notify"] is True  # a different action is unaffected
        later = {i["action_id"]: i for i in overdue_report(s, overdue_ws, today=TODAY, now=datetime.now(timezone.utc) + timedelta(hours=21))}
        assert later["A-late-9"]["notify"] is True
        strict = overdue_report(s, overdue_ws, today=TODAY, rules=EscalationRules(escalate_after_days=2))
        assert {i["level"] for i in strict} == {"escalation"}


def test_overdue_report_and_event_endpoints(client, overdue_ws):  # noqa: F811
    r = client.get(f"/workspaces/{overdue_ws}/actions/overdue-report", params={"today": TODAY.isoformat()}).json()
    assert r["count"] == 2 and r["to_notify"] == 2
    ok = client.post(f"/workspaces/{overdue_ws}/actions/A-late-2/events",
                     json={"event_type": "reminder_sent", "actor": "n8n", "notes": "sent"})
    assert ok.status_code == 201
    r = client.get(f"/workspaces/{overdue_ws}/actions/overdue-report", params={"today": TODAY.isoformat()}).json()
    assert r["to_notify"] == 1
    hist = client.get(f"/workspaces/{overdue_ws}/actions/A-late-2").json()["history"]
    assert hist[-1]["event_type"] == "reminder_sent" and hist[-1]["actor"] == "n8n"
    assert client.post(f"/workspaces/{overdue_ws}/actions/nope/events", json={"event_type": "comment", "actor": "x"}).status_code == 404
    bad = client.post(f"/workspaces/{overdue_ws}/actions/A-late-2/events", json={"event_type": "deleted", "actor": "x"})
    assert bad.status_code == 422


def test_alerts_created_since_filter(client, overdue_ws):  # noqa: F811
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    assert client.get(f"/workspaces/{overdue_ws}/alerts", params={"created_since": future}).json() == []


def test_mock_connector_is_deterministic_and_plants_defects():
    m = MockConnector(seed=1)
    a = m.fetch("w", since=date(2024, 6, 1), until=date(2025, 9, 1), import_batch_id="b")
    b = m.fetch("w", since=date(2024, 6, 1), until=date(2025, 9, 1), import_batch_id="b")
    assert [r["review_id"] for r in a.reviews] == [r["review_id"] for r in b.reviews]
    part = m.fetch("w", since=date(2025, 3, 1), until=date(2025, 4, 1), import_batch_id="b")
    assert {r["review_id"] for r in part.reviews} <= {r["review_id"] for r in a.reviews}  # date ranges compose

    def share(reviews, topic):
        return sum(topic in r["source_payload"]["planted_topics"] for r in reviews) / len(reviews)

    pro = [r for r in a.reviews if r["product_id"] == "mock-p-nimbus-pro"]
    before = [r for r in pro if r["review_date"].date() < m.defect_start]
    after = [r for r in pro if r["review_date"].date() >= m.defect_start]
    # planted 4% -> 22%; ~240-360 reviews per side, so allow sampling noise
    assert share(before, "charging") < 0.08 and share(after, "charging") > 0.12
    x2 = [r for r in a.reviews if r["product_id"] == "mock-p-nimbus-x2"]
    assert x2 and min(r["review_date"].date() for r in x2) >= m.launch_date
    x2_early = [r for r in x2 if r["review_date"].date() < m.launch_date + timedelta(days=m.launch_defect_days)]
    assert share(x2_early, "connectivity") > 3 * BASE_RATES["connectivity"]
    assert all(r["source"] == "mock" and r["product_name"].endswith("(mock)") for r in a.reviews)
    assert all(r["language"] == "en" for r in a.reviews[:50])


def test_mock_sync_endpoint_is_idempotent(client):  # noqa: F811
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    body = {"since": "2025-05-01", "until": "2025-06-01"}
    first = client.post(f"/workspaces/{ws}/connectors/mock/sync", json=body).json()
    assert first["inserted"] == first["reviews_generated"] > 0 and first["embedded"] == first["inserted"]
    assert {p["kind"] for p in first["planted"]} == {"emerging_issue", "launch_issue"}
    again = client.post(f"/workspaces/{ws}/connectors/mock/sync", json=body).json()
    assert again["inserted"] == 0 and again["skipped_existing"] == first["reviews_generated"]
