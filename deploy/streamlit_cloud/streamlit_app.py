"""Streamlit Community Cloud entry point: the whole CXPilot stack in one free app.

On the first visit after the app (re)starts, this:
1. downloads the prepared Postgres data directory (Hugging Face dataset) and unpacks it;
2. starts Postgres 16 + pgvector with ``pgserver`` (pip-installed, no system packages);
3. starts the CXPilot API on 127.0.0.1:8000 in a background thread;
then runs the normal web app (frontend/streamlit_app.py) against it. Later visits reuse
the running stack. Changes made by visitors last until the app restarts.

Set CXPILOT_ANTHROPIC_API_KEY (or LLM_API_KEY) in the app's secrets to allow new
AI investigations; without one they are turned off so the public link costs nothing.
"""

from __future__ import annotations

import os
import runpy
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DATA_URL = os.environ.get(
    "CXPILOT_PGDATA_URL", "https://huggingface.co/datasets/ammu0709/cxpilot-demo-db/resolve/main/pgdata.tar.gz"
)
HOME = Path(os.environ.get("CXPILOT_HOME", "/tmp/cxpilot"))
PGDATA = HOME / "pgdata"
API = "http://127.0.0.1:8000"

st.set_page_config(page_title="CXPilot", page_icon="📈", layout="wide")


def _secrets_to_env() -> None:
    try:
        for k, v in st.secrets.items():
            if isinstance(v, str):
                os.environ.setdefault(k, v)
    except Exception:  # no secrets file
        pass


def _fetch_data(status) -> None:
    if (PGDATA / "PG_VERSION").exists():
        return
    HOME.mkdir(parents=True, exist_ok=True)
    archive = HOME / "pgdata.tar.gz"
    status.update(label="First start: downloading the demo database (about 2 GB)…")
    with urllib.request.urlopen(DATA_URL) as r, open(archive, "wb") as f:
        shutil.copyfileobj(r, f, length=8 << 20)
    status.update(label="First start: unpacking the demo database…")
    tmp = HOME / "pgdata.partial"
    shutil.rmtree(tmp, ignore_errors=True)
    with tarfile.open(archive) as t:
        t.extractall(tmp, filter="data")
    os.chmod(tmp, 0o700)
    archive.unlink()
    tmp.rename(PGDATA)


def _api_up() -> bool:
    try:
        with urllib.request.urlopen(f"{API}/health", timeout=2):
            return True
    except Exception:
        return False


@st.cache_resource(show_spinner=False)
def start_stack(_status) -> str:
    """Once per app process (concurrent first visitors wait for the same start)."""
    status = _status
    _secrets_to_env()
    _fetch_data(status)
    status.update(label="Starting the database…")
    import pgserver

    server = pgserver.get_server(str(PGDATA), cleanup_mode=None)
    os.environ["DATABASE_URL"] = f"postgresql+psycopg://postgres@/cxpilot?host={PGDATA}"
    if not (os.environ.get("CXPILOT_ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
            or os.environ.get("LLM_API_KEY")):
        os.environ["LLM_ENABLED"] = "false"
    os.environ.setdefault("CXPILOT_ENV", "demo")
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, check=True,
                   env=os.environ.copy())
    if not _api_up():
        status.update(label="Starting the API and loading the language models…")
        import uvicorn

        from backend.api.main import app

        config = uvicorn.Config(app, host="127.0.0.1", port=8000, log_level="warning")
        threading.Thread(target=uvicorn.Server(config).run, daemon=True).start()
        for _ in range(300):
            if _api_up():
                break
            time.sleep(1)
    return server.get_uri()


box = st.empty()
if not _api_up():
    with box.container():
        with st.status("Starting CXPilot. The first visit after a restart takes a few minutes…") as s:
            start_stack(s)
box.empty()
os.environ["CXPILOT_API_URL"] = API
runpy.run_path(str(ROOT / "frontend" / "streamlit_app.py"), run_name="__main__")
