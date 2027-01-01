"""The one command that checks CXPilot: every test, then the running app.

    python scripts/check.py              # tests and app
    python scripts/check.py --app-only   # only the app (seconds)

It needs a Postgres server with pgvector. TEST_DATABASE_URL says where (default: the local socket). It makes
databases of its own there, drops them at the end and never opens the real `cxpilot` database. It calls no
paid service: a local stand-in plays the AI provider, and it lies on purpose so the verifier has work to do.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
SERVER = make_url(os.environ.get("TEST_DATABASE_URL", "postgresql+psycopg:///cxpilot_test?host=/var/run/postgresql"))
KEY = "check-key"
CSV = """Product,SKU,Stars,Date,Review,Author
Acme Blender,BL-1,1,2022-01-03,It is loud and annoying when blending.,alice
Acme Blender,BL-1,5,2022-01-05,Works fine and looks nice on the counter.,bob
Acme Blender,BL-1,6,2022-01-06,Rating just out of range,carol
"""

# ------------------------------------------------------------------ the stand-in AI

ANSWERS = {
    "RetrievalPlan": {"search_queries": ["loud and annoying"], "rating_focus": "all", "reasoning": "Noise complaints."},
    "AnalysisResult": {
        "summary": "Customers say the blender is loud. It annoys 87% of buyers.",
        "findings": [
            {"statement": "A customer finds the blender loud.", "evidence": ["E1"], "confidence": "low"},
            {"statement": "INVENTED-SOURCE the motor burns out.", "evidence": ["E99"], "confidence": "high"},
            {"statement": "INVENTED-NUMBER noise annoys 87% of buyers.", "evidence": ["E1"], "confidence": "high"},
        ],
        "uncertainty": "Few reviews.",
        "recommended_action": {
            "title": "Measure blender noise", "description": "Check the noise level.", "department": "Quality",
            "priority": "medium", "next_step": "Test one unit.", "evidence": ["E1"],
        },
    },
}


class FakeAI(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        name = body["tools"][0]["function"]["name"]
        call = {"id": "call_1", "type": "function", "function": {"name": name, "arguments": json.dumps(ANSWERS[name])}}
        out = json.dumps({
            "id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "tool_calls",
                         "message": {"role": "assistant", "content": None, "tool_calls": [call]}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *_):
        pass


# ------------------------------------------------------------------ the rules

failed: list[str] = []


def rule(name: str, holds: bool, seen: object = "") -> None:
    print(f"  {'ok  ' if holds else 'FAIL'} {name}" + ("" if holds else f"\n       saw: {str(seen)[:600]}"), flush=True)
    if not holds:
        failed.append(name)


def use_the_app(url: str, env: dict[str, str]) -> None:
    anyone, c = httpx.Client(base_url=url, timeout=60), httpx.Client(base_url=url, timeout=60, headers={"X-API-Key": KEY})
    upload = lambda ws: c.post(f"/workspaces/{ws}/imports/csv", files={"file": ("r.csv", CSV, "text/csv")})  # noqa: E731

    first = upload("check_a")
    refused = [anyone.get("/workspaces").status_code, anyone.get("/workspaces/check_a/overview").status_code,
               anyone.get("/workspaces", headers={"X-API-Key": KEY + "x"}).status_code]
    rule("Data needs the right API key", refused == [401, 401, 401], refused)

    a, again = first.json(), upload("check_a").json()
    rule("An import keeps good rows, refuses a 6-star row, and adds nothing the second time",
         (a.get("inserted"), len(a.get("rejected", [])), again.get("inserted")) == (2, 1, 0), (a, again))

    inv = c.post("/workspaces/check_a/investigations", json={"question": "Why is the blender annoying?"}).json()["investigation_id"]
    path = f"/workspaces/check_a/investigations/{inv}"
    for _ in range(120):
        got = c.get(path).json()
        if got["status"] != "running":
            break
        time.sleep(0.25)
    if got["status"] != "awaiting_approval":
        rule("An investigation runs and then waits for a person", False, got)
        return
    said = json.dumps(got["analysis"])
    rule("Made-up sources and numbers never reach the reader",
         "blender loud" in said and not any(x in said for x in ("INVENTED", "E99", "87%")), said)

    c.post("/workspaces/check_b/imports/csv", files={"file": ("r.csv", "Product,Date,Review\nKettle,2022-02-01,Nice kettle\n", "text/csv")})
    other = [c.get(f"/workspaces/check_b/investigations/{inv}").status_code,
             c.get(f"/workspaces/check_b/actions/{got['action_id']}").status_code,
             c.get("/workspaces/check_b/overview").json()["reviews"],
             [h["product_name"] for h in c.get("/workspaces/check_b/reviews/search", params={"q": "loud blender"}).json()
              if h["product_name"] != "Kettle"]]
    rule("One workspace never sees another's data", other == [404, 404, 1, []], other)

    act = f"/workspaces/check_a/actions/{got['action_id']}"
    around = [c.get(act).json()["status"]] + [
        c.post(act, json={"to_status": s, "actor": "robot"}).status_code for s in ("approved", "assigned", "in_progress")]
    decide = {"decision": "approve", "reviewer": "Dana"}
    done = c.post(f"{path}/decision", json=decide).status_code
    after = c.get(act).json()
    twice = c.post(f"{path}/decision", json=decide).status_code
    who = [h["actor"] for h in after["history"] if h["to_status"] == "approved"]
    seen = (around, done, after["status"], who, twice)
    rule("Only a named person's decision approves an action, and only once",
         around == ["pending_approval", 409, 409, 409] and done == 200 and after["status"] == "approved"
         and len(who) == 1 and "Dana" in who[0] and twice == 409, seen)

    page = subprocess.run([sys.executable, "-c", PAGE], cwd=ROOT, text=True, capture_output=True, timeout=120,
                          env={**env, "CXPILOT_API_URL": url, "CXPILOT_API_KEY": KEY, "CXPILOT_WORKSPACE": "check_a"})
    rule("The web app's first page opens on this data", page.returncode == 0, page.stdout + page.stderr[-600:])


PAGE = """
from streamlit.testing.v1 import AppTest
at = AppTest.from_file("frontend/streamlit_app.py", default_timeout=90).run()
bad = [e.value for e in at.exception] + [e.value for e in at.error]
assert not bad and at.sidebar.selectbox[0].value == "check_a", bad or "wrong workspace"
"""


# ------------------------------------------------------------------ start and stop


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def check_app(admin) -> None:
    name, port = f"cxpilot_check_{os.getpid()}", free_port()
    ai = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI)
    threading.Thread(target=ai.serve_forever, daemon=True).start()
    env = {
        **os.environ, "PYTHONPATH": str(ROOT), "CXPILOT_API_KEY": KEY, "CXPILOT_ENV": "check", "LLM_ENABLED": "true",
        "DATABASE_URL": SERVER.set(database=name).render_as_string(hide_password=False),
        # These win over a .env file, so a real key is never used.
        "LLM_PROVIDER": "openrouter", "LLM_BASE_URL": f"http://127.0.0.1:{ai.server_port}", "LLM_API_KEY": "none",
        "CXPILOT_ANTHROPIC_API_KEY": "", "ANTHROPIC_API_KEY": "", "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
    }
    server, log = None, tempfile.TemporaryFile("w+")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, check=True, stdout=log, stderr=log)
        server = subprocess.Popen([sys.executable, "-m", "uvicorn", "scripts.check_app:app", "--port", str(port)],
                                  cwd=ROOT, env=env, stdout=log, stderr=log)
        url = f"http://127.0.0.1:{port}"
        for _ in range(240):
            try:
                if server.poll() is not None or httpx.get(f"{url}/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.25)
        use_the_app(url, env)
    except Exception as exc:  # the app broke before a rule could be judged
        rule("The app starts and answers", False, repr(exc))
    finally:
        if server:
            server.terminate()
            server.wait(20)
        ai.shutdown()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        if failed:
            log.seek(0)
            print("\nEnd of the app's log:\n" + log.read()[-3000:])


def main() -> int:
    os.environ["NO_PROXY"] = ",".join(filter(None, [os.environ.get("NO_PROXY"), "127.0.0.1"]))
    admin = create_engine(SERVER.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            vector = conn.scalar(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'"))
    except Exception as exc:
        vector = None
        print(f"No Postgres server at {SERVER.render_as_string()}: {str(exc).splitlines()[0]}")
    if not vector:
        # Without this stop most tests would skip themselves and the run would still look green.
        print("NOT CHECKED. Start a Postgres server with pgvector, or set TEST_DATABASE_URL.")
        return 1

    print("The running app:")
    check_app(admin)
    if "--app-only" not in sys.argv:
        print("\nThe tests:", flush=True)
        if subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs"], cwd=ROOT).returncode:
            failed.append("pytest")
    print(f"\nFAILED: {'; '.join(failed)}" if failed else "\nALL GOOD")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
