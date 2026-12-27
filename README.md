# CXPilot

AI-powered customer experience intelligence and product quality monitoring for consumer electronics.
CXPilot turns English-language customer reviews into evidence-backed insights, emerging-issue alerts,
Product Launch Pulse reports and trackable actions.

**Website:** https://amisha-0709.github.io/CXPilot/ (the landing page in `site/`, published by GitHub Pages on each push to `main`).

**Live demo:** https://cxpilot.streamlit.app/ (free, no login, Streamlit Community Cloud; the first visit after a restart takes a few minutes; see [deployment](docs/deployment.md)).

## Status
Features are listed only once they run and are tested.

| Area | Status |
|---|---|
| Unified review and product schema (Pydantic) | Implemented, tested |
| Amazon Reviews 2023 sample builder: product selection, sampling, cleaning, language ID, quality flags | Implemented, tested |
| Postgres + pgvector storage with workspace isolation and import provenance (Alembic) | Implemented, tested |
| Evidence retrieval: passage embeddings, hybrid vector + keyword search, cross-encoder rerank | Implemented, tested |
| LangGraph investigation: plan → retrieve → analyze → verify → human approval (Postgres checkpoints) → action + audit trail | Implemented, tested with fake LLMs; live end-to-end run with the Claude API (`claude-haiku-5-5`) on the demo workspace |
| Complaint topics (20-topic taxonomy, sentence encoder fine-tuned on Claude-labelled sentences), monthly trends with counts | Implemented, tested; held-out micro F1 0.67 (was 0.58), and no praise or unplanted topics tagged on the mock ground truth ([details](docs/topics_and_alerts.md)) |
| Emerging-issue alerts: recent vs baseline window, Fisher exact test, Benjamini-Hochberg, minimum-n rules, one-command investigation | Implemented, tested; replayed on the demo workspace |
| Launch Pulse: first N days vs age-matched category peers, ok / no-baseline / insufficient-data states, investigation hand-off | Implemented, tested; run on the demo workspace ([details](docs/launch_pulse.md)) |
| HTTP API (FastAPI, API-key auth) and web app (Streamlit): overview, alerts, Launch Pulse, topics, investigations with approve/reject, action tracker, CSV import | Implemented, tested (API); UI checked against the demo workspace ([details](docs/web_app.md)) |
| CSV import: column aliases, validation with per-row reasons, cleaning, language ID, idempotent loads, embedding + tagging | Implemented, tested |
| Automations: n8n overdue-action reminders/escalation and weekly alert digest (run end to end in n8n); Make Drive → CSV import → Sheets blueprint (not yet imported into Make) | Implemented ([details](docs/automations.md)) |
| Mock connector with planted defects (ground-truth scenario for alerts and Launch Pulse) | Implemented, tested |
| Judge.me import: a store's own reviews through the official API | Implemented, tested against a fake server shaped like the API spec; not yet run on a real store ([details](docs/automations.md#judgeme-connector)) |

- [Research report](docs/research/research_report.md): competitors, data rights, API feasibility, methods, risks, proposed MVP
- [Data sources](docs/data_sources.md): what the demo data is, how to build it, schema mapping, limitations
- [Evidence retrieval](docs/retrieval.md): storage, search pipeline, and the measurements behind each choice
- [Investigation workflow](docs/investigation_workflow.md): the LangGraph graph, guarantees, action lifecycle
- [Deployment](docs/deployment.md): free public demo on Streamlit Community Cloud, plus a Docker alternative
- [Topics, trends and alerts](docs/topics_and_alerts.md): taxonomy, tagger accuracy, alert test and rules
- [Launch Pulse](docs/launch_pulse.md): age-matched baseline, report states, tests
- [API and web app](docs/web_app.md): running it, endpoints, CSV format
- [Automations and connectors](docs/automations.md): n8n and Make workflows, Judge.me and mock connectors, ground-truth results
- [Development environment](docs/development_environment.md): cloud environment, Postgres + pgvector, network and secrets

## Quick start
```bash
pip install -r requirements.txt
alembic upgrade head                                       # needs Postgres with pgvector (DATABASE_URL)
pytest
python scripts/build_amazon_sample.py --max-lines 200000   # quick dev sample
python scripts/load_sample.py                              # load into Postgres and embed
python scripts/topics.py tag                               # complaint topics
uvicorn backend.api.main:app --port 8000                   # API (docs at /docs)
streamlit run frontend/streamlit_app.py                    # web app
```

## Data usage
The MVP demo uses the **Amazon Reviews 2023** dataset (McAuley Lab, UCSD) for research and portfolio purposes only.
Its authors do not assign a licence, so raw review data is **not** redistributed in this repository; only
acquisition scripts and manifests are committed. Commercial use relies on customer-owned exports (CSV) and authorised connectors.
