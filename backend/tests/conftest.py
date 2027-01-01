"""Shared fixtures. Database tests use a throwaway database (cxpilot_test by
default, or TEST_DATABASE_URL) migrated with Alembic; they are skipped when no
Postgres server is reachable."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from backend.config.settings import Settings

# A developer's .env (API key, LLM switched off, their own database) must not change test results.
Settings.model_config["env_file"] = None

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TEST_URL = "postgresql+psycopg:///cxpilot_test?host=/var/run/postgresql"


@pytest.fixture(scope="session")
def db_engine():
    url = make_url(os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_URL))
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"Postgres not available: {exc}")

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "backend/database/migrations"))
    cfg.attributes["database_url"] = url.render_as_string(hide_password=False)
    command.upgrade(cfg, "head")

    engine = create_engine(url)
    yield engine
    engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture
def db_session(db_engine):
    """Session inside a transaction that is rolled back after each test."""
    from sqlalchemy.orm import Session

    conn = db_engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    yield session
    session.close()
    trans.rollback()
    conn.close()
