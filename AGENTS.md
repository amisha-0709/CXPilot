# CXPilot
CXPilot reads a brand's customer reviews, warns when a complaint starts to rise, and turns it into a fix that a person approves and follows up.

## Product
- **For:** small and mid-size online brands whose team reads reviews by hand. Electronics came first; other consumer products should work
  too *(guess: how far the topics fit other categories is not measured)*. The problem is in `docs/PROBLEM.md`.
- **Must do well:** find a real rise in complaints early, show the reviews and numbers behind it, and keep a fix moving to its end.
- **Won't do:** contact customers, post replies or promise refunds. The AI never decides a number, and never approves a fix.
- `docs/STATUS.md` says what works, what breaks and what is only a demo. Read it before you claim a feature works, and update it when that changes.

## Design
Read `DESIGN.md` before you change anything people see: it holds the colours, type and spacing of the web app and the landing page.
Plain words, short sentences. Orange-red means a complaint or an alert and nothing else, and colour never carries meaning alone.
Never invent testimonials, customers, numbers or prices. Label sample data as sample data.

## Security
- **Customers' reviews:** each brand has its own workspace, and nothing may cross it. Never put real reviews in git, in logs or on the public demo.
- **Keys and store tokens:** only in `.env` or the host's secrets. A Judge.me token is used for one import, and never stored or logged.
- **The API:** with `CXPILOT_API_KEY` set, every route with data needs it. `/health` and the API's own
  description (`/docs`, `/openapi.json`) stay open.
- **Review text is untrusted:** the AI gets it as data, has no tools, and its claims are checked against the reviews and statistics.
- **Accepted for now:** no user accounts. The public demo has no login and anyone can change it, because it resets on restart. So don't host
  more than one real brand's data online before there are accounts.
- **Open:** the demo's database snapshot is a public download with Amazon research reviews in it. `docs/STATUS.md` has the plan.

## Commands
Set up as in `README.md`, steps 1 to 5.
- `pytest`: runs the tests. Needs Postgres with pgvector. With the database of `compose.yaml`, set
  `TEST_DATABASE_URL=postgresql+psycopg://cxpilot:cxpilot@127.0.0.1:5433/cxpilot_test` first. The database with that name is deleted and made again,
  so never point it at real data. Two runs at the same time need two names.
- `python scripts/load_synthetic.py`: loads the invented sample reviews
- `uvicorn backend.api.main:app --port 8000` and `streamlit run frontend/streamlit_app.py`: start the API and the web app

**Traps**
- The first run downloads language models from Hugging Face. Without them, two tests of the topic model skip: say so.
- The web app only talks to the API, never to the database. A new database column needs an Alembic migration.
- A list of words that decides a review's language must be tried on several product categories: "Mila" and "Tera" are brands, "garam" is a spice mix.
- `.env` must not change test results: `backend/tests/conftest.py` switches it off.

## Check your work
`pytest` checks everything, in about a minute. Besides the other tests, `backend/tests/test_running_app.py` starts the real API on a free port
with a throwaway database, uses it over HTTP, opens all 7 web pages against it, and stops it. Only the AI provider is a stand-in, so it costs
nothing. Working means: every test passes, and none of that file is skipped.

It holds these rules, and each test was seen to fail when its rule was broken:
- Without the right key, no route but `/health` can be read or changed.
- A rating outside 1 to 5 is refused, and importing again never adds or changes a stored review.
- A brand never sees another brand's reviews, products, investigations or actions. Alerts and launch reports are not tried here.
- An AI claim with an invented source or number is removed.
- No fix is worked on without a person's approval: a proposed one only moves through its investigation's decision, made once, and a rejected
  one only when a person approves it.
- The public demo never asks for a store's token.

What you add or fix gets its own step there, through the running program. The pages run without a browser, so look at a changed screen
yourself. Real AI answers, a real Judge.me store and the n8n and Make workflows are not checked: say so when you touch them.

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
- **A person decides every merge into `main`,** once the check is green and the review has nothing open, because `main` goes live by itself
  (see "Ask first"). Merges into a feature's own branch are the agent's.
- **Commits carry the owner's name only:** author `amisha-0709` with GitHub's noreply address, and no co-author, tool or session lines. Keep old
  branches, and never rewrite the history of `main`.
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
1. Read `npx --yes github:AgentlyLabs/openfactory#v1.33.0 guide factory`: it says what a page can hold.
2. Change the page, or add one.
3. Run `npx --yes github:AgentlyLabs/openfactory#v1.33.0 setup`, which adds the agent files a new role needs.
4. Run `npx --yes github:AgentlyLabs/openfactory#v1.33.0` and repair what it finds about `factory/`. Only when that is nothing is the change done.

## Ask first
Reading, tests, builds, edits in this project, branches and merges into them go without asking. Ask before you delete data, send a message,
spend money, change who has access, or do something in production that can't be undone. Here that means:
- merging into `main`: it redeploys the public demo, and the landing page when `site/` changed
- replacing or deleting the demo's database snapshot on Hugging Face
- running investigations with a real AI key, since each one costs money
- connecting a real store, or importing a real brand's reviews
- switching on a workflow that sends email, or writing to a prospect
