---
name: Where it runs
does: is what people use, so a mistake here reaches them
kind: service
---
# Where it runs

| What | Where | What puts a change there |
|---|---|---|
| Public demo | https://cxpilot.streamlit.app (Streamlit Community Cloud) | A merge into `main` redeploys it by itself |
| Landing page | https://amisha-0709.github.io/CXPilot/ | A merge into `main` that changes `site/`, through `.github/workflows/pages.yml` |
| Demo data | A Hugging Face dataset | `scripts/publish_cloud_snapshot.py`, by a person |

**A person decides every merge into `main`.**

**See that it works:** open the demo, and wake it when it sleeps (about 90 seconds; 3 to 5 minutes after a full restart). The overview must show its
reviews, and the page you changed must open. New packages must also be in `deploy/streamlit_cloud/requirements.txt`, or the demo won't start.

**Go back:** `git revert <the merge or commit>`, then push that to `main` after a person's yes. Going back does not undo a database migration.

Settings and the details are in `docs/deployment.md`. Keys go in the host's own secrets, and never in the project.
