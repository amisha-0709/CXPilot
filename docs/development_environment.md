# CXPilot cloud environment — what was set up

Environment: **cxpilot** (personal, `env_01VX4ACjTuw2NB77ZcigPP9Z`). This session was moved onto it.

## Repository
- `amisha-0709/CXPilot` is public and **empty** (no commits). Cloud sessions can now push to it.
- Attached to cloud sessions with push access.

## Setup script (saved, runs on fresh containers)
1. `apt-get install postgresql-16-pgvector`. Postgres 16 is preinstalled; the script starts it.
2. Creates a passwordless local superuser `root` (Unix-socket peer auth), a `cxpilot` database, and `CREATE EXTENSION vector` (pgvector 0.6.0).
3. If the repo has a `requirements.txt`, it creates `.venv` with `uv` and installs it. It uses the PyTorch **CPU** index, which cuts the environment from 6.2 GB to 1.5 GB.

Tested: ran twice, idempotent, about 28 s with a sample stack (FastAPI, pandas, scikit-learn, psycopg, pgvector, LangGraph, Streamlit, sentence-transformers, torch 2.15+cpu, pytest). This is **unproven on a fresh container** until the next new session starts on this environment.

## Network (limited; PyPI/npm/apt and MCP hosts allowed by default)
| Host | Why |
|---|---|
| huggingface.co, cdn-lfs.huggingface.co, cdn-lfs.hf.co, cas-bridge/cas-server.xethub.hf.co, us.aws.cdn.hf.co | Amazon Reviews 2023 files and embedding models |
| download.pytorch.org, download-r2.pytorch.org | CPU-only torch wheels |
| zenodo.org | Annotated UX review corpus (evaluation) |
| amazon-reviews-2023.github.io | Dataset documentation |

Not added: data.mendeley.com (you didn't select it). Add it and any vendor API hosts (Trustpilot, Bazaarvoice, Amazon SP-API) only when that work starts.

## Variables (non-secret)
- `DATABASE_URL=postgresql+psycopg:///cxpilot?host=/var/run/postgresql`
- `CXPILOT_ENV=development`

## Secrets (proxy-injected; values never in the repo or variables)
- **openrouter.ai**: working (verified 200).
- **generativelanguage.googleapis.com**: a credential is saved, but Google returns `API_KEY_SERVICE_BLOCKED`. The key's restrictions in Google Cloud Console do not allow the Generative Language API. Fix it under *APIs & Services → Credentials → the key → API restrictions*, or create a key in Google AI Studio, then update it in the environment settings.
- The proxy injects keys into headers. Code that requires an env var such as `OPENROUTER_API_KEY` should be given a placeholder like `proxy-injected`.

## Later, when needed
- n8n: `npx n8n` works through npm (registry reachable). It is not preinstalled because it is large and not needed yet.
- Make is SaaS-only. A Make scenario must call a publicly reachable CXPilot API, which a cloud session cannot expose; plan a small deployment or tunnel for that demo.
