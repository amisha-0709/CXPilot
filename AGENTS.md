# CXPilot
CXPilot turns customer reviews of consumer electronics into findings with cited evidence, early alerts and actions a person approves.
[CONTEXT.md](CONTEXT.md) explains the whole project: read it before your first change. Its details live in `docs/`.

## Product
- **For:** product, quality and customer-experience teams at electronics brands that can't afford the large tools. Today it is a portfolio
  project on research data: no user interviews were done and no brand uses it yet.
- **Must do well:** show the reviews behind every claim, compare a launch with similar products at the same age, and say "not enough data"
  when that is true.
- **Won't do:** scrape sites, reply to customers, or handle languages other than English.
- Say what was measured and on which data. Never describe a planned feature as done: README's status table lists only what runs and is tested.

## Design
[DESIGN.md](DESIGN.md) holds colours, type, layout and the web app's rules: read it before changing `site/` or `frontend/`. In short: plain
sentences first and statistics second, green means normal, and orange-red means a complaint or an alert and nothing else.

## Security
- **Workspaces stay apart.** `workspace_id` is in every key, and every service function takes it. One brand never sees another's reviews.
- **A person approves actions.** No code path lets the AI, an automation or a shortcut do it.
- **Review text is untrusted.** It goes to the AI as data inside a marked block, and that AI has no tools.
- **No secrets and no raw reviews in Git.** Keys come from the environment. The dataset's licence does not allow sharing its reviews.
- **Not a concern:** the public demo has no login by design. It holds public research data, and its changes are lost on restart.

## Commands
Python 3.12 and Postgres 16 with pgvector. Keep packages in a virtual environment.
- `pip install torch --index-url https://download.pytorch.org/whl/cpu`, then `pip install -r requirements.txt`: the CPU build saves about 5 GB
- `python scripts/check.py`: checks everything
- `python scripts/check.py --app-only`: only the running app, about 10 seconds
- `pytest`: only the tests. **Without Postgres most of them skip and it still looks green**, so trust the check instead
- `alembic upgrade head`, then `uvicorn backend.api.main:app --port 8000` and `streamlit run frontend/streamlit_app.py`: the app on your own database

`TEST_DATABASE_URL` points the tests and the check at another Postgres server. Both make and drop databases of their own there, and the
one it names is dropped, so never name one you want to keep. `DATABASE_URL` is the app's.

## Check your work
`python scripts/check.py` checks everything. It starts the real API on a throwaway database, uses it, opens the web app's first page, then
runs the tests. Working means: the last line is `ALL GOOD`. It costs nothing: a local stand-in plays the AI, and small stand-ins replace the
downloaded models. So it says nothing about how good the AI's answers are, nor about how the pages look: open those yourself.

- What you add or fix gets its own step in that check, through the running app.
- Three tests in `test_topic_model_regression.py` need the real models from Hugging Face. They skip without them: say so in your report.
- It holds these rules:
  1. Data needs the right API key.
  2. An import refuses bad rows, and the same file twice adds nothing.
  3. Made-up sources and numbers never reach the reader.
  4. One workspace never sees another's data.
  5. Only a named person's decision approves an action, and only once.

When it fails, fix the cause and run it again. Never skip, delete or loosen a check to make it pass.

## How we work
- **One agent leads:** the one the person talks to. It cuts the work into tasks, hands them on where that helps, follows each to the end and
  answers for the result.
- **The roles are kept apart.** No agent holds two of them for the same change.
- **One task, one fresh session,** on its own branch in its own worktree. The parts of one feature join its branch at once. The review and
  the full check run once, before that branch goes to main.
- **Fix the cause.** A bug fix comes with a test that failed before it. When the same kind of problem shows up twice, change the design
  instead of patching it again. Never skip, delete or loosen a test to make it pass.
- **A second agent, in a fresh session that didn't write the change, reviews it before it merges,** a small fix included. It looks for what
  breaks, not for style. A change to what "Security" protects gets two reviewers.
- **After you open a pull request,** read failed checks and comments, fix the cause, and go on until it is through.
- **The repository owner merges.** A merge to `main` goes live at once: the [demo](docs/deployment.md) and the landing page both publish from it.
  Bring the owner a green check and a review with nothing open, and ask for the yes.
- **A reviewer looks first for** a query without `workspace_id`, an AI sentence that skips the verifier, a way to approve without a person, a
  migration that can't run on the demo's data, and a claim in the docs that nothing measured. Style is not a finding.
- **What the person agreed stays agreed.** Don't ask twice, and don't narrow or delay it without saying so.
- The last message about every change ends with one of these lines: `Reviewed by: <which agent, and what it found>` or `Not reviewed`.
- When a person corrects you, a review finds a real problem, or a check fails for a reason you should have known, add the missing fact to
  the file it belongs in, in the same pull request.

## The factory
`factory/` says how this team is set up. Read your role's page, and follow the page of the work that fits. Give what you hand on the result
wanted, what is left out and how to check it.
- `factory/roles/`: one page for each role, with what it does and never does
- `factory/workflows/`: one page for each kind of work, with its steps, who does each, and where a person comes in

It can be changed: another role, another order, another place where a person decides. To do that:
1. Read `npx --yes --allow-git=root github:AgentlyLabs/openfactory#v1.35.0 guide factory`: it says what a page can hold.
2. Change the page, or add one.
3. Run `npx --yes --allow-git=root github:AgentlyLabs/openfactory#v1.35.0 setup`, which adds the agent files a new role needs.
4. Run `npx --yes --allow-git=root github:AgentlyLabs/openfactory#v1.35.0` and repair what it finds about `factory/`. Only when that is nothing is the change done.

## Ask first
Reading, tests, builds, edits in this project and branches go without asking. Ask before you:
- merge to `main`, or reboot the live demo
- publish to Hugging Face: the database copy (`scripts/publish_cloud_snapshot.py`) or the topic model (`scripts/train_topic_encoder.py --push`)
- call a paid AI, like `scripts/label_topics.py` or `scripts/investigate.py` with a real key
- delete data, send a message, change who has access, or add a paid service
