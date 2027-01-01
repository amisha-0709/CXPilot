# Deployment (free): Streamlit Community Cloud

The public demo runs at no cost on **Streamlit Community Cloud**. It needs no login and is reachable from anywhere.
Postgres (with pgvector), the API and the web app all run inside the single Streamlit app.

**Live app:** https://cxpilot.streamlit.app/

Hugging Face Docker Spaces were tried first. They now require a paid PRO plan, so the Hugging Face side is used
only for free file hosting: the database snapshot lives in the public dataset
[`ammu0709/cxpilot-demo-db`](https://huggingface.co/datasets/ammu0709/cxpilot-demo-db).

```
deploy/streamlit_cloud/streamlit_app.py   (the app's entry point)
  first visit after a (re)start, about 3–5 minutes:
  ├─ download pgdata.tar.gz (2 GB) from the HF dataset → extract to /tmp/cxpilot/pgdata
  ├─ pgserver: Postgres 16.2 + pgvector, local socket only
  ├─ alembic upgrade head
  └─ FastAPI on 127.0.0.1:8000 in a background thread (not public)
  every visit: runs frontend/streamlit_app.py against that API
```
Resource use measured in a copy of the cloud setup (Python 3.12, same requirements): about 1.7 GB RAM in total.
The free tier allows about 2.7 GB.

## Publish the live link (one time, about 5 minutes)
1. Sign in at **https://share.streamlit.io** with the GitHub account that can see `amisha-0709/CXPilot`.
2. Click **Create app** → **Deploy a public app from GitHub**, then fill in:
   - Repository: `amisha-0709/CXPilot`
   - Branch: `main`
   - Main file path: `deploy/streamlit_cloud/streamlit_app.py`
   - App URL: pick a name, e.g. `cxpilot` → `https://cxpilot.streamlit.app`
3. Open **Advanced settings** and set **Python version 3.12**.
   - Leave Secrets empty. Without a key, the demo has no AI cost (see below).
4. Click **Deploy**.
   - Installing packages takes about 5–10 minutes the first time.
   - The first page view then shows "Starting CXPilot…" while the database downloads.

Streamlit Cloud reads `requirements.txt` from the main file's folder (`deploy/streamlit_cloud/`). That file pins the
CPU-only torch wheel and `pgserver`, so the root `requirements.txt` is unaffected.

## How the public demo behaves
- **No login, by design.** Anyone with the link can browse the dashboards, open investigations and change actions.
- **Changes reset on restart.**
  - The database is a copy of the snapshot inside the app container.
  - When the app restarts, visitors' changes disappear and the demo returns to the snapshot.
- **New AI investigations are off by default.**
  - With no LLM key, `LLM_ENABLED=false`:
    - stored investigations stay readable and approvable;
    - the "Investigate" buttons are disabled;
    - the API returns 503.
  - This keeps the public link from spending money.
- **To turn investigations on:**
  1. In the app's **Settings → Secrets**, add `CXPILOT_ANTHROPIC_API_KEY = "..."` (Claude), or `LLM_API_KEY = "..."` for any OpenAI-compatible endpoint (see `backend/config/settings.py`).
  2. Reboot the app.
- **Sleep:** a free app sleeps after several days without visitors. A visitor then clicks "wake up", and the boot above runs again.
- **The API is not exposed.** The n8n and Make automations ([automations.md](automations.md)) run against a local deployment.

## Update the live app
- **Code changes:** merge to `main`. Streamlit Cloud redeploys on its own.
- **Data changes:** rebuild and upload the snapshot, then reboot the app from its menu:
  ```bash
  bash scripts/export_demo_db.sh                               # local DB → deploy/data/cxpilot.dump
  pip install pgserver==0.1.4 huggingface_hub
  HF_TOKEN=hf_... python scripts/publish_cloud_snapshot.py     # → pgdata.tar.gz on the HF dataset
  ```
  The snapshot must come from `pgserver`'s own Postgres build, which the script uses. A data directory from another
  Postgres install may not start under `pgserver`. The script also sets `dynamic_shared_memory_type = mmap`:
  hosted containers can have a tiny `/dev/shm`, which otherwise breaks parallel index builds, VACUUM and queries.

## Alternative: one Docker container
The `Dockerfile` (Ubuntu 24.04 + Postgres 16 + pgvector, snapshot baked in) runs the same stack on any Docker host:
```bash
bash scripts/export_demo_db.sh
cd deploy/data && python -m http.server 8765 &      # serve the snapshot to the build
docker build --network host --build-arg DB_DUMP_URL=http://127.0.0.1:8765/cxpilot.dump -t cxpilot .
docker run -p 7860:7860 cxpilot                       # → http://localhost:7860
```
Behind a TLS-inspecting proxy, also pass `--secret id=extra_ca,src=<ca.pem>` and the proxy build args.

## Hindi reviews
Off by default, also on the public demo, whose host has too little memory. To analyse reviews in Hindi or Hindi mixed with English:
1. Use a server with about 2.2 GB of memory more than without it (about 4 GB in total), and 2 GB of free disk space.
2. Run `pip install -r requirements.txt` again, for `sentencepiece`.
3. Set `TRANSLATE_HINDI=true` and restart the API. The first import downloads the model (1.9 GB).
4. For reviews that are already stored, run `python scripts/translate_reviews.py --workspace-id NAME`, then check for alerts again.

If the model can't be loaded, an import stops with an error before anything is stored. If a long import stops halfway, import the file
again: it goes on where it stopped. Reviews from an import that stopped with an older version can lack their topics;
`python scripts/topics.py --workspace NAME tag` finds them again for the whole workspace. Numbers and limits: `docs/topics_and_alerts.md`.

## Verification
**Streamlit Cloud setup.** Checked in a `python:3.12-slim` container running as a non-root user, with the cloud
`requirements.txt`, the snapshot served over HTTP, and `streamlit run deploy/streamlit_cloud/streamlit_app.py`:
- a fresh start downloads the snapshot and boots the stack (24 s with the file served locally; the 2 GB download adds time on the cloud);
- all seven pages render (157,507 reviews; demo + mock workspaces);
- the Investigate buttons are disabled and the public-demo notice shows.

The live app was published at https://cxpilot.streamlit.app/ by the repository owner.

**Docker image.**
- It restores all 157,507 reviews and starts in about 6 seconds.
- Every page renders, smart search works, and starting an investigation is refused with the explanation above.
