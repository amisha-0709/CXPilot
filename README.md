# CXPilot

**Find the product problem to fix first.** CXPilot reads a brand's customer reviews, spots complaints that are rising, shows the reviews behind them, and suggests one fix for a person to approve and track. It is for online brands that sell electronics and home products.

![How CXPilot works: reviews in, statistics, AI investigation, a person decides, output](docs/architecture.svg)

**Live demo:** https://cxpilot.streamlit.app (if it is asleep, press the wake-up button and wait a few minutes) · **Landing page:** https://amisha-0709.github.io/CXPilot/

**Status:** an early version. It works on test data. No brand has used it on real reviews yet.

| Read this | For |
|---|---|
| [Problem statement](docs/PROBLEM.md) | Who has the problem, what they do today, what it costs |
| [What works and what doesn't](docs/STATUS.md) | An honest list from a run on a fresh copy |

## Set it up

You need [Python 3.12](https://www.python.org/downloads/), [Git](https://git-scm.com/downloads) and [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running). Allow about 8 GB of free disk space. No AI key is needed.

**1. Get the code**
```bash
git clone https://github.com/amisha-0709/CXPilot.git
cd CXPilot
```

**2. Make a Python environment and turn it on**

Mac or Linux:
```bash
python3.12 -m venv .venv
source .venv/bin/activate
```
Windows (PowerShell):
```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
```

**3. Install the packages**
```bash
pip install -r requirements.txt
```
On Linux without a graphics card, run `pip install torch --index-url https://download.pytorch.org/whl/cpu` first. It saves several GB.

**4. Create your settings file.** It works as it is, and git ignores it.
```bash
cp .env.example .env
```

**5. Start the database and create the tables**
```bash
docker compose up -d --wait
alembic upgrade head
```

**6. Load the sample data.** The first run also downloads the language models from Hugging Face.
```bash
python scripts/load_synthetic.py
```

**7. Start the API**
```bash
uvicorn backend.api.main:app --port 8000
```

**8. Start the web app** in a second terminal, in the same folder with the environment turned on
```bash
streamlit run frontend/streamlit_app.py
```

Open http://localhost:8501. You should see an alert about charging problems on "Nimbus Buds Pro (mock)".

## Sample data

All of it is invented, so it is safe to share.

| What | Where |
|---|---|
| 2,621 reviews of 5 earbuds, with two planted problems | loaded by `scripts/load_synthetic.py` |
| 594 reviews of one product, as an ordinary review export | [`datasets/samples/synthetic_reviews.csv`](datasets/samples/synthetic_reviews.csv) |

To try the import, open **Import reviews**, type a new workspace name such as `trial`, and upload the CSV. Then pick that workspace, open **Alerts**, choose **Check for new alerts** and enter 1 June 2025.

Your own CSV needs the review text, the review date and a product name or id. A star rating helps.

The online demo uses a larger research dataset, [Amazon Reviews 2023](docs/data_sources.md). Its authors give no licence, so it is for research and demonstration only, and no Amazon reviews are stored in this repository.

## Turn on AI investigations (optional)

In `.env`, set `LLM_ENABLED=true` and fill in one key: `CXPILOT_ANTHROPIC_API_KEY` (Claude) or `LLM_API_KEY` (OpenRouter). Then restart the API. Each investigation uses paid credit, and sends the reviews it cites to that provider.

## Keep it safe

- Keys belong in `.env` only. Never put them in code.
- Without `CXPILOT_API_KEY`, anyone who can reach the API can use it. Set one before running it anywhere but your own computer.
- Never commit real customer reviews.

## Run the tests

The tests make temporary databases and delete them afterwards. They also start the real API and open every page of the web app, so they need the database from step 5. The AI is a stand-in, so they cost nothing.

Mac or Linux:
```bash
TEST_DATABASE_URL=postgresql+psycopg://cxpilot:cxpilot@127.0.0.1:5433/cxpilot_test pytest
```
Windows (PowerShell):
```powershell
$env:TEST_DATABASE_URL="postgresql+psycopg://cxpilot:cxpilot@127.0.0.1:5433/cxpilot_test"; pytest
```

## Find your way around

| Folder | What is in it |
|---|---|
| `backend/` | API, statistics, AI workflow, imports, database, tests |
| `frontend/` | Web app |
| `scripts/` | Commands for loading data and running the analysis |
| `automations/` | n8n and Make workflows |
| `deploy/`, `Dockerfile` | The online demo, and a one-container version |
| `site/` | Landing page |

More detail: [full project context](CONTEXT.md) · [API and web app](docs/web_app.md) · [topics and alerts](docs/topics_and_alerts.md) · [Launch Pulse](docs/launch_pulse.md) · [AI investigations](docs/investigation_workflow.md) · [evidence search](docs/retrieval.md) · [automations and Judge.me](docs/automations.md) · [deployment](docs/deployment.md) · [data sources](docs/data_sources.md) · [research report](docs/research/research_report.md)
