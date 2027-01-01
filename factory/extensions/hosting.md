---
name: Where it runs
does: is what people use, so a mistake here reaches them
kind: service
---
# Where it runs

- **The demo:** https://cxpilot.streamlit.app/ on Streamlit Community Cloud. A merge to `main` puts a change there by itself.
  [docs/deployment.md](../../docs/deployment.md) says how it starts and how its data is updated.
- **The landing page:** `site/`, published to GitHub Pages by `.github/workflows/pages.yml` when a merge to `main` changes it.
- **See that it works:** open the demo after the merge. The first visit after a restart takes 3 to 5 minutes. Then open Alerts and one investigation.
- **Go back:** `git revert -m 1 <merge commit>` on a branch, then merge that to `main`. For a squashed merge, leave out `-m 1`.
  A database migration is not undone by this: the demo's database is a copy, so a reboot restores it from the published snapshot.

Putting something live is for the repository owner. Keys live in the Streamlit app's Secrets, and their values never stand in the project.
