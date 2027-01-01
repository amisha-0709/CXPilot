"""HTTP API tests: real Postgres, fake LLMs, hashing embedder, hand-built tagger (no network)."""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.api.main import app
from backend.api.services import Services
from backend.config.settings import get_settings
from backend.intelligence.embeddings import HashingEmbedder
from backend.intelligence.reranking import KeywordOverlapReranker
from backend.tests.test_investigation_graph import ANALYSIS, BATTERY_PLAN, FakeAnalyst, FakePlanner
from backend.tests.test_topics_alerts import loud_tagger

CSV = """Product,SKU,Stars,Date,Review,Title,Author,Category
Acme Blender,BL-1,2,2022-01-03,It is loud and annoying when blending.,Too loud,alice,Kitchen
Acme Blender,BL-1,5,2022-01-05,Works fine and looks nice on the counter.,Great,bob,Kitchen
Acme Blender,BL-1,9,2022-01-06,Rating out of range,Bad,carol,Kitchen
Acme Blender,BL-1,4,not a date,Some text,Hmm,dave,Kitchen
Acme Kettle,KT-9,3,1641600000,The battery dies after three hours of light use,Meh,erin,Kitchen
Acme Kettle,KT-9,3,1641600000,The battery dies after three hours of light use,Meh,erin,Kitchen
"""


@pytest.fixture(scope="module")
def client(db_engine):
    svc = Services(
        engine=db_engine,
        database_url=db_engine.url.render_as_string(hide_password=False),
        embedder=HashingEmbedder,
        reranker=KeywordOverlapReranker,
        planner=lambda: FakePlanner(BATTERY_PLAN.model_copy(update={"product_ids": [], "product_category": None})),
        analyst=lambda: FakeAnalyst(ANALYSIS),
        tagger=loud_tagger,
    )
    app.state.services = svc
    with TestClient(app) as c:
        yield c
    del app.state.services


@pytest.fixture(scope="module")
def ws(client):
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    r = client.post(f"/workspaces/{ws}/imports/csv", files={"file": ("export.csv", CSV, "text/csv")})
    assert r.status_code == 200, r.text
    return ws, r.json()


def test_health_and_api_key(client, monkeypatch):
    assert client.get("/health").json() == {"status": "ok", "llm_enabled": True, "public_demo": False}
    monkeypatch.setenv("CXPILOT_API_KEY", "s3cret")
    get_settings.cache_clear()
    try:
        assert client.get("/workspaces").status_code == 401
        assert client.get("/workspaces", headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.get("/workspaces", headers={"X-API-Key": "s3cret"}).status_code == 200
    finally:
        monkeypatch.delenv("CXPILOT_API_KEY")
        get_settings.cache_clear()


def test_csv_import_maps_columns_rejects_bad_rows_and_is_idempotent(client, ws):
    name, first = ws
    assert first["rows_in_file"] == 6 and first["inserted"] == 3 and first["products"] == 2
    reasons = sorted(r["reason"] for r in first["rejected"])
    assert reasons == [
        "duplicate of an earlier row in this file",
        "missing or unreadable review date",
        "rating must be a number from 1 to 5",
    ]
    assert first["column_map"]["review_text"] == "Review" and first["column_map"]["product_id"] == "SKU"
    assert first["embedded"] == 3 and first["topic_mentions"] >= 1  # the "loud" review
    again = client.post(f"/workspaces/{name}/imports/csv", files={"file": ("export.csv", CSV, "text/csv")}).json()
    assert again["inserted"] == 0 and again["skipped_existing"] == 3

    bad = client.post(f"/workspaces/{name}/imports/csv", files={"file": ("x.csv", "a,b\n1,2\n", "text/csv")})
    assert bad.status_code == 422 and "missing required column" in bad.json()["detail"]


def test_unknown_workspace_is_404(client):
    assert client.get("/workspaces/nope/overview").status_code == 404


def test_overview_products_topics(client, ws):
    name, _ = ws
    o = client.get(f"/workspaces/{name}/overview").json()
    assert o["products"] == 2 and o["reviews"] == 3 and o["tagged_mentions"] >= 1
    products = client.get(f"/workspaces/{name}/products").json()
    assert {p["product_category"] for p in products} == {"kitchen"}
    s = client.get(f"/workspaces/{name}/topics/summary").json()
    assert s["total_reviews"] == 3 and s["topics"][0]["topic"] == "noise" and s["topics"][0]["reviews"] == 1
    trend = client.get(f"/workspaces/{name}/topics/noise/trend").json()
    assert trend == [{"month": "2022-01-01", "reviews": 3, "mentions": 1, "rate": pytest.approx(1 / 3)}]
    assert client.get(f"/workspaces/{name}/topics/nope/trend").status_code == 404
    hits = client.get(f"/workspaces/{name}/reviews/search", params={"q": "battery dies"}).json()
    assert hits and "battery" in hits[0]["excerpt"]


def test_investigation_approval_and_action_tracking(client, ws):
    name, _ = ws
    r = client.post(f"/workspaces/{name}/investigations", json={"question": "Why do kettle batteries die?"})
    assert r.status_code == 202
    inv = r.json()["investigation_id"]
    detail = client.get(f"/workspaces/{name}/investigations/{inv}").json()  # background task ran in TestClient
    assert detail["status"] == "awaiting_approval", detail
    assert detail["pending_approval"] and detail["analysis"]["findings"]
    action_id = detail["action_id"]

    early = client.post(f"/workspaces/{name}/actions/{action_id}", json={"to_status": "approved", "actor": "x"})
    assert early.status_code == 409  # approval goes through the investigation

    done = client.post(f"/workspaces/{name}/investigations/{inv}/decision",
                       json={"decision": "approve", "reviewer": "lead@example.com"}).json()
    assert done["status"] == "completed" and done["action_id"] == action_id
    again = client.post(f"/workspaces/{name}/investigations/{inv}/decision", json={"decision": "approve", "reviewer": "x"})
    assert again.status_code == 409

    a = client.post(f"/workspaces/{name}/actions/{action_id}",
                    json={"actor": "lead", "suggested_owner": "QA team", "due_date": "2020-01-01"}).json()
    assert a["status"] == "approved" and a["suggested_owner"] == "QA team"
    assert client.get(f"/workspaces/{name}/actions", params={"overdue": True}).json()[0]["action_id"] == action_id
    bad = client.post(f"/workspaces/{name}/actions/{action_id}", json={"to_status": "resolved", "actor": "lead"})
    assert bad.status_code == 409
    a = client.post(f"/workspaces/{name}/actions/{action_id}",
                    json={"to_status": "in_progress", "actor": "qa", "notes": "testing units"}).json()
    assert a["status"] == "in_progress" and a["allowed_next"] == ["resolved"]
    assert [e["event_type"] for e in a["history"]] == ["proposed", "approved", "updated", "status_changed"]
    assert client.get(f"/workspaces/{name}/overview").json()["actions_overdue"] == 1


def test_alerts_and_launch_pulse_endpoints(client, ws):
    name, _ = ws
    run = client.post(f"/workspaces/{name}/alerts/run", json={"as_of": "2022-02-01"}).json()
    assert run["pairs_tested"] == 0 and run["new_alerts"] == [] and run["pairs_insufficient_data"] >= 1
    assert client.get(f"/workspaces/{name}/alerts").json() == []
    assert client.get(f"/workspaces/{name}/alerts/ALR-x").status_code == 404

    cands = client.get(f"/workspaces/{name}/launch-pulse/candidates").json()
    assert {c["early_reviews"] for c in cands} == {1, 2}
    pid = next(c["product_id"] for c in cands if c["early_reviews"] == 2)
    rep = client.post(f"/workspaces/{name}/launch-pulse", json={"product_id": pid}).json()
    assert rep["status"] == "insufficient_data" and rep["launch_date"] == date(2022, 1, 3).isoformat()
    assert client.get(f"/workspaces/{name}/launch-pulse/{rep['report_id']}").json()["report_id"] == rep["report_id"]
    assert client.get(f"/workspaces/{name}/launch-pulse").json()[0]["status"] == "insufficient_data"
    assert client.post(f"/workspaces/{name}/launch-pulse", json={"product_id": "nope"}).status_code == 404


def test_investigations_can_be_turned_off(client, monkeypatch, db_engine):
    from backend.config.settings import get_settings
    from backend.database.session import session_scope
    from backend.services.review_store import ensure_workspace

    with session_scope(db_engine) as s:
        ensure_workspace(s, "demo_off")

    monkeypatch.setattr(get_settings(), "llm_enabled", False)
    assert client.get("/health").json()["llm_enabled"] is False
    r = client.post("/workspaces/demo_off/investigations", json={"question": "Why do ice makers fail?"})
    assert r.status_code == 503 and "turned off" in r.json()["detail"]


def test_a_change_that_could_not_be_saved_is_never_answered_with_success(client, ws, monkeypatch):
    """The answer must wait for the commit. Otherwise the next request can still see the old state."""
    from contextlib import contextmanager

    from backend.api import main

    real = main.session_scope

    @contextmanager
    def commit_fails(engine):
        with real(engine) as s:
            yield s
            raise RuntimeError("the database went away during the commit")

    monkeypatch.setattr(main, "session_scope", commit_fails)
    quiet = TestClient(app, raise_server_exceptions=False)
    assert quiet.post(f"/workspaces/{ws[0]}/alerts/run", json={"as_of": "2022-02-01"}).status_code == 500
