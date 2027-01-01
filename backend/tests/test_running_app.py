"""The check that uses the real program: starts the API as a server on a free port with a throwaway
database, uses it over HTTP, opens the web pages against it, and stops it.

Only the AI provider is replaced, by a small local server that answers like OpenRouter, so a run costs
nothing. Unlike the other database tests this file fails, not skips, when Postgres is missing:
a check that skipped the program must not look green.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from backend.tests.conftest import DEFAULT_TEST_URL, ROOT

KEY = "check-key"
HEAD = "review_id,sku,product,stars,date,review,category\n"
KETTLE = "The kettle battery dies after three hours and it will not charge."
CSV_A = HEAD + f"""low,KT-9,Acme Kettle,1,2025-01-03,{KETTLE},Kitchen
high,KT-9,Acme Kettle,5,2025-01-04,Boils quickly and looks lovely on the counter.,Kitchen
too-low,KT-9,Acme Kettle,0,2025-01-05,The battery is dead.,Kitchen
too-high,KT-9,Acme Kettle,6,2025-01-06,The battery is superb.,Kitchen
"""
CSV_B = HEAD + "only,LP-1,Other Brand Lamp,2,2025-01-03,The lamp battery dies after two days and then it will not turn on.,Lighting\n"

PLAN = {"search_queries": ["battery dies quickly"], "rating_focus": "all", "reasoning": "battery complaints"}
ANALYSIS = {
    "summary": "A customer reports that the battery dies.",
    "findings": [
        {"statement": "The battery dies early for a customer.", "evidence": ["E1"], "confidence": "low"},
        {"statement": "Invented source.", "evidence": ["E99"], "confidence": "high"},
        {"statement": "73% of customers complain about the battery.", "evidence": ["E1"], "confidence": "high"},
    ],
    "uncertainty": "Very few reviews.",
    "recommended_action": {"title": "Test the battery", "description": "Reproduce the fault.", "department": "Quality",
                           "priority": "high", "next_step": "Test returned units.", "evidence": ["E1"]},
}


class FakeAI(BaseHTTPRequestHandler):
    """Answers chat completions with the tool call the app asked for."""

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        name = body["tools"][0]["function"]["name"]
        call = {"id": "call_1", "type": "function",
                "function": {"name": name, "arguments": json.dumps(PLAN if name == "RetrievalPlan" else ANALYSIS)}}
        out = json.dumps({
            "id": "x", "object": "chat.completion", "created": 0, "model": "stand-in",
            "choices": [{"index": 0, "finish_reason": "tool_calls",
                         "message": {"role": "assistant", "content": None, "tool_calls": [call]}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):
        pass


# The real API with translation switched on. Only the 1.9 GB model is a stand-in: it knows one sentence.
TRANSLATING_API = """
from backend.api.main import app
from backend.intelligence import translation

class StandIn:
    name = "stand-in"
    def translate(self, texts):
        return ["The battery dies after two hours." for _ in texts]

translation.get_translator = lambda: StandIn()
"""
HINDI = "Do ghante mein hi band ho jata hai, bilkul bekar"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_api(folder, db_url: str, module: str = "backend.api.main", **settings: str) -> tuple[subprocess.Popen, str]:
    """The API as a person starts it, but never with their keys or .env (it is read from the working folder)."""
    private = ("API_KEY", "LLM_", "DATABASE_URL", "CXPILOT_")
    env = {k: v for k, v in os.environ.items() if not any(p in k for p in private)}
    env |= {"PYTHONPATH": str(ROOT), "DATABASE_URL": db_url, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1", **settings}
    port = _free_port()
    log = folder / f"api-{port}.log"
    with open(log, "w") as out:
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", f"{module}:app", "--port", str(port)],
                                cwd=folder, env=env, stdout=out, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(240):
        try:
            if proc.poll() is None and httpx.get(f"{url}/health", trust_env=False).status_code == 200:
                return proc, url
        except httpx.TransportError:
            pass
        if proc.poll() is not None:
            break
        time.sleep(0.25)
    proc.kill()
    proc.wait()
    pytest.fail(f"the API did not start:\n{log.read_text()[-3000:]}")


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    folder = tmp_path_factory.mktemp("app")
    base = make_url(os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_URL))
    url = base.set(database=f"{base.database}_app_{uuid.uuid4().hex[:8]}")  # two runs at once must not meet
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")

    def sql(*statements: str) -> None:
        with admin.connect() as conn:
            for s in statements:
                conn.execute(text(s))

    drop = f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'
    try:
        sql(drop, f'CREATE DATABASE "{url.database}"')
    except Exception as exc:
        pytest.fail(f"The check needs Postgres with pgvector (see README.md, TEST_DATABASE_URL): {exc}")

    ai = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI)
    threading.Thread(target=ai.serve_forever, daemon=True).start()
    started: list[subprocess.Popen] = []
    try:
        db_url = url.render_as_string(hide_password=False)
        subprocess.run([sys.executable, "-m", "alembic", "-c", str(ROOT / "alembic.ini"), "upgrade", "head"], cwd=ROOT,
                       env={**os.environ, "DATABASE_URL": db_url}, check=True, capture_output=True)
        proc, private = _start_api(folder, db_url, CXPILOT_API_KEY=KEY, LLM_PROVIDER="openrouter", LLM_API_KEY="stand-in",
                                   LLM_BASE_URL=f"http://127.0.0.1:{ai.server_port}/v1")
        started.append(proc)
        proc, public = _start_api(folder, db_url, CXPILOT_ENV="demo", LLM_ENABLED="false")
        started.append(proc)
        (folder / "translating_api.py").write_text(TRANSLATING_API)
        proc, hindi = _start_api(folder, db_url, "translating_api", CXPILOT_API_KEY=KEY, TRANSLATE_HINDI="true", LLM_ENABLED="false")
        started.append(proc)
        with httpx.Client(base_url=private, headers={"X-API-Key": KEY}, timeout=180, trust_env=False) as http:
            first = {ws: _import(http, ws, csv) for ws, csv in (("brand-a", CSV_A), ("brand-b", CSV_B))}
            yield SimpleNamespace(http=http, private=private, public=public, hindi=hindi, first=first, db_url=db_url)
    finally:
        for proc in started:
            proc.terminate()
        for proc in started:
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        ai.shutdown()
        ai.server_close()
        sql(drop)
        admin.dispose()


def _import(http: httpx.Client, ws: str, csv: str) -> dict:
    r = http.post(f"/workspaces/{ws}/imports/csv", files={"file": ("reviews.csv", csv, "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()


def test_nothing_is_readable_without_the_right_key(app):
    for path in ("/workspaces", "/topics", "/workspaces/brand-a/overview", "/workspaces/brand-a/reviews/search?q=battery"):
        for headers in ({}, {"X-API-Key": KEY[:-1]}, {"X-API-Key": KEY + "x"}):
            assert httpx.get(app.private + path, headers=headers, trust_env=False).status_code == 401, (path, headers)
        assert app.http.get(path).status_code == 200


def test_every_route_but_health_needs_the_key(app):
    routes = [(method, re.sub(r"\{\w+\}", "brand-a", path))
              for path, methods in app.http.get("/openapi.json").json()["paths"].items() for method in methods]
    assert len(routes) > 20 and any(m == "post" for m, _ in routes)
    open_routes = [(m, p) for m, p in routes if httpx.request(m, app.private + p, trust_env=False).status_code != 401]
    assert open_routes == [("get", "/health")]


def test_import_keeps_ratings_1_to_5_and_never_changes_a_stored_review(app):
    first = app.first["brand-a"]
    assert first["inserted"] == 2, first
    assert [r["reason"] for r in first["rejected"]] == ["rating must be a number from 1 to 5"] * 2
    again = _import(app.http, "brand-a", CSV_A.replace(KETTLE, "Changed: the kettle battery is perfect."))
    assert (again["inserted"], again["skipped_existing"]) == (0, 2)
    hits = app.http.get("/workspaces/brand-a/reviews/search", params={"q": "battery dies"}).json()
    found = " ".join(h["excerpt"] for h in hits)
    assert "dies after three hours" in found and "Changed" not in found
    assert app.http.get("/workspaces/brand-a/overview").json()["reviews"] == 2


def test_a_rise_made_only_of_short_complaints_raises_an_alert(app):
    short = ["Doesn't fit", "Did not fit", "It doesn't fit", "They don't fit", "These do not fit", "This does not fit at all."] * 2
    rows = [f"old{i},SC-1,Snap Strap,5,2024-{5 + i % 6:02d}-{1 + i % 28:02d},Great strap number {i} and the colour still looks lovely.,Wearables"
            for i in range(130)]
    rows += [f"new{i},SC-1,Snap Strap,5,2025-03-{2 + i % 28:02d},Lovely strap number {i} that looks good on my wrist.,Wearables" for i in range(60)]
    rows += [f"bad{i},SC-1,Snap Strap,1,2025-03-{10 + i:02d},\"{s}\",Wearables" for i, s in enumerate(short)]
    _import(app.http, "brand-short", HEAD + "\n".join(rows) + "\n")
    overview = app.http.get("/workspaces/brand-short/overview").json()
    assert overview["reviews_english"] == overview["reviews"] == 202
    run = app.http.post("/workspaces/brand-short/alerts/run", json={"as_of": "2025-04-01"})
    assert run.status_code == 200, run.text
    alerts = app.http.get("/workspaces/brand-short/alerts").json()
    assert {a["topic"] for a in alerts} == {"comfort_fit"}, alerts


def test_a_brand_never_sees_another_brands_reviews(app):
    for ws, own, other in (("brand-a", "Acme Kettle", "Other Brand Lamp"), ("brand-b", "Other Brand Lamp", "Acme Kettle")):
        names = {h["product_name"] for h in app.http.get(f"/workspaces/{ws}/reviews/search", params={"q": "battery dies", "k": 50}).json()}
        assert own in names and other not in names
        assert {p["product_name"] for p in app.http.get(f"/workspaces/{ws}/products").json()} == {own}


def _investigate(app, ws: str) -> tuple[str, dict]:
    """Runs an investigation until it waits for a person; returns its path and details."""
    r = app.http.post(f"{ws}/investigations", json={"question": "Why does the battery die?"})
    assert r.status_code == 202, r.text
    inv = f"{ws}/investigations/{r.json()['investigation_id']}"
    for _ in range(240):
        detail = app.http.get(inv).json()
        if detail["status"] != "running":
            break
        time.sleep(0.25)
    assert detail["status"] == "awaiting_approval", detail
    return inv, detail


def test_ai_claims_are_checked_and_a_person_approves_the_fix_once(app):
    ws = "/workspaces/brand-a"
    inv, detail = _investigate(app, ws)
    # The invented source and the invented 73% are gone; the supported claim stays.
    assert [f["statement"] for f in detail["analysis"]["findings"]] == ["The battery dies early for a customer."]

    action = f"{ws}/actions/{detail['action_id']}"
    for status in ("approved", "rejected", "reopened", "assigned", "in_progress", "resolved"):
        assert app.http.post(action, json={"to_status": status, "actor": "someone"}).status_code == 409, status
    waiting = app.http.get(action).json()
    assert waiting["status"] == "pending_approval" and waiting["allowed_next"] == []
    # Another brand sees neither the investigation nor the action, in a list or by its id.
    for kind, own in (("investigations", inv), ("actions", action)):
        assert len(app.http.get(f"{ws}/{kind}").json()) == 1
        assert app.http.get(f"/workspaces/brand-b/{kind}").json() == []
        assert app.http.get(own.replace("brand-a", "brand-b")).status_code == 404

    decision = {"decision": "approve", "reviewer": "lead"}
    assert app.http.post(f"{inv}/decision", json=decision).status_code == 200
    assert app.http.get(action).json()["status"] == "approved"
    assert app.http.post(f"{inv}/decision", json=decision).status_code == 409
    assert app.http.get(action).json()["status"] == "approved"


def test_a_rejected_fix_cannot_be_worked_on_until_a_person_approves_it(app):
    ws = "/workspaces/brand-c"
    _import(app.http, "brand-c", CSV_A)
    inv, detail = _investigate(app, ws)
    action = f"{ws}/actions/{detail['action_id']}"
    assert app.http.post(f"{inv}/decision", json={"decision": "reject", "reviewer": "lead"}).status_code == 200
    for status in ("reopened", "pending_approval", "assigned", "in_progress", "resolved"):
        assert app.http.post(action, json={"to_status": status, "actor": "someone"}).status_code == 409, status
    rejected = app.http.get(action).json()
    assert rejected["status"] == "rejected" and rejected["allowed_next"] == ["approved"]

    r = app.http.post(action, json={"to_status": "approved", "actor": "head of product", "notes": "changed my mind"})
    assert r.status_code == 200, r.text
    last = r.json()["history"][-1]
    assert (last["from_status"], last["to_status"], last["actor"]) == ("rejected", "approved", "head of product")
    # Approved work can be finished and reopened as before.
    for status in ("in_progress", "resolved", "reopened", "in_progress"):
        assert app.http.post(action, json={"to_status": status, "actor": "qa"}).status_code == 200, status


def _store_status(app, detail: dict, status: str, investigation: str | None = None) -> None:
    """Puts an action in a state that older versions of CXPilot could leave behind."""
    engine = create_engine(app.db_url)
    with engine.begin() as conn:
        conn.execute(text("UPDATE actions SET status = :s WHERE action_id = :a"), {"s": status, "a": detail["action_id"]})
        if investigation:
            conn.execute(text("UPDATE investigations SET status = :s WHERE investigation_id = :i"),
                         {"s": investigation, "i": detail["investigation_id"]})
    engine.dispose()


def test_fixes_stored_by_older_versions_need_an_approval_too_and_are_never_stuck(app):
    ws = "/workspaces/brand-d"
    _import(app.http, "brand-d", CSV_A)
    inv, detail = _investigate(app, ws)
    action = f"{ws}/actions/{detail['action_id']}"

    def move(status):
        return app.http.post(action, json={"to_status": status, "actor": "someone"}).status_code

    # Changed while the investigation still waits: only the decision counts, and it is carried out.
    _store_status(app, detail, "in_progress")
    assert app.http.get(action).json()["allowed_next"] == [] and move("resolved") == move("approved") == 409
    assert app.http.post(f"{inv}/decision", json={"decision": "reject", "reviewer": "lead"}).status_code == 200
    assert app.http.get(action).json()["status"] == "rejected"

    # Reopened or even finished after a rejection: a person has to approve it first.
    for status in ("reopened", "in_progress", "resolved"):
        _store_status(app, detail, status)
        assert app.http.get(action).json()["allowed_next"] == ["approved", "rejected"]
        assert move("in_progress") == move("resolved") == move("reopened") == 409

    # Waiting although the investigation was decided: a person can still decide.
    _store_status(app, detail, "pending_approval")
    assert app.http.get(action).json()["allowed_next"] == ["approved", "rejected"]
    assert move("in_progress") == 409 and move("approved") == 200 and move("in_progress") == 200


def test_a_hindi_review_is_counted_when_translation_is_on_and_reported_as_not_analysed_when_it_is_off(app):
    csv = HEAD + f"h1,BT-1,Acme Phone,1,2024-02-01,\"{HINDI}\",Phones\nh2,BT-1,Acme Phone,5,2024-02-02,Muy buena calidad del producto y muy bonito,Phones\n"
    off = _import(app.http, "brand-hindi-off", csv)
    assert (off["inserted"], off["translated"], off["not_analysed"], off["topic_mentions"]) == (2, 0, 2, 0)

    with httpx.Client(base_url=app.hindi, headers={"X-API-Key": KEY}, timeout=180, trust_env=False) as http:
        on = _import(http, "brand-hindi", csv)
        assert (on["inserted"], on["translated"], on["not_analysed"]) == (2, 1, 1) and on["topic_mentions"] >= 1
        summary = http.get("/workspaces/brand-hindi/topics/summary").json()
        assert summary["total_reviews"] == 1 and "battery" in {t["topic"] for t in summary["topics"]}, summary
        hits = http.get("/workspaces/brand-hindi/reviews/search", params={"q": "battery dies"}).json()
        # Found by its translation, shown in the customer's own words.
        assert [(h["excerpt"], h["translated"]) for h in hits] == [(HINDI, True)]


PAGES = ("overview", "alerts", "topics", "launches", "investigations", "actions", "import")


@pytest.fixture
def open_page(app, monkeypatch):
    """Runs the real web app script for one page, without a browser."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    before = dict(os.environ)  # the web app loads .env into the environment
    navigation = st.navigation

    def go(page: str, api: str):
        os.environ.update(CXPILOT_API_URL=api, CXPILOT_API_KEY=KEY, CXPILOT_WORKSPACE="brand-a", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        monkeypatch.setattr(st, "navigation", lambda pages: navigation([p for p in pages if (p.url_path or "overview") == page]))
        st.cache_data.clear()
        at = AppTest.from_file(str(ROOT / "frontend/streamlit_app.py"), default_timeout=60).run()
        assert not at.exception and not at.error, (page, at.exception, at.error)
        return at

    yield go
    st.cache_data.clear()
    os.environ.clear()
    os.environ.update(before)


@pytest.mark.parametrize("page", PAGES)
def test_every_page_opens(open_page, app, page):
    assert open_page(page, app.private).main.children, "the page is empty"


def test_the_public_demo_never_asks_for_a_stores_token(open_page, app):
    def token_fields(api):
        return [t.label for t in open_page("import", api).text_input if "token" in t.label.lower()]

    assert token_fields(app.private) == ["Private API token"]
    assert token_fields(app.public) == []
    warnings = [w.value for w in open_page("import", app.public).warning]
    assert any("don't use real customer reviews" in w for w in warnings)


def test_action_brief_cli(tmp_path):
    cmd = [sys.executable, str(ROOT / "scripts/action_brief.py")]
    sample = tmp_path / "sample.html"
    subprocess.run([*cmd, "--sample", "--out", str(sample)], check=True)
    page = sample.read_text(encoding="utf-8")
    assert page == (ROOT / "site/sample-brief.html").read_text(encoding="utf-8")
    assert "28 of 474 reviews" in page and "29 of 120 reviews" in page
    assert 'href="https://amisha-0709.github.io/CXPilot/#contact"' in page
    assert "Invented reviews" in page and "sample-brief.html" in (ROOT / "site/index.html").read_text(encoding="utf-8")

    source = tmp_path / "coded.csv"
    output = tmp_path / "private.html"
    data = "id,product,date,complaint,excerpt\n1,Buds,2025-01-01,0,\n2,Buds,2025-02-01,1,<script>\n"
    command = [*cmd, "--csv", str(source), "--out", str(output), "--split", "2025-02-01",
               "--issue", "Fit", "--owner", "QA", "--check", "Check fit", "--metric", "Recount next month"]
    for bad in (data + "2,Buds,2025-02-02,0,\n", data.replace("2,Buds", "2,Other"),
                data.replace(",0,", ",?,"), data.replace("2025-01", "2025-02")):
        source.write_text(bad, encoding="utf-8")
        assert subprocess.run(command, capture_output=True).returncode == 2
        assert not output.exists()
    source.write_text(data, encoding="utf-8")
    subprocess.run(command, check=True)
    private = output.read_text(encoding="utf-8")
    assert "&lt;script&gt;" in private and "<script>" not in private
    assert "0 of 1 reviews" in private and "1 of 1 reviews" in private
    assert "Invented" not in private and "href=" not in private
