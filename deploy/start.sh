#!/usr/bin/env bash
# Run time: Postgres (local socket only), the API on 127.0.0.1:8000, the web app on 0.0.0.0:${PORT:-7860}.
set -euo pipefail
if [ -z "${CXPILOT_ANTHROPIC_API_KEY:-}${ANTHROPIC_API_KEY:-}${LLM_API_KEY:-}" ]; then
  export LLM_ENABLED=false  # public demo without an LLM key: stored investigations only
fi
pg_ctl -D "$PGDATA" -o "-k /tmp -c listen_addresses=''" -l /tmp/postgres.log -w start
alembic upgrade head
uvicorn backend.api.main:app --host 127.0.0.1 --port 8000 --log-level warning &
for _ in $(seq 1 120); do curl -sf http://127.0.0.1:8000/health >/dev/null && break; sleep 1; done
exec streamlit run frontend/streamlit_app.py --server.port "${PORT:-7860}" --server.address 0.0.0.0 \
  --server.headless true --server.enableXsrfProtection false --server.enableCORS false --browser.gatherUsageStats false --client.toolbarMode minimal
