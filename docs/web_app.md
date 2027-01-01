# API and web app

```
Streamlit UI ─┐
n8n / Make ───┼──► FastAPI (backend/api/main.py) ──► services ──► Postgres + pgvector
curl ─────────┘                                  └─► LangGraph investigations (background)
```

The UI uses only the public API. It never reads the database directly, so anything the UI can do, an automation can do too.

## Run
```bash
alembic upgrade head
uvicorn backend.api.main:app --port 8000           # interactive docs: http://localhost:8000/docs
streamlit run frontend/streamlit_app.py            # http://localhost:8501
```

| Variable | Used by | Meaning |
|---|---|---|
| `CXPILOT_API_KEY` | API, UI | Shared secret sent in the `X-API-Key` header. Leave it unset only for local development, where there is then no auth. |
| `CXPILOT_API_URL` | UI | API base URL (default `http://localhost:8000`) |
| `CXPILOT_WORKSPACE` | UI | Workspace selected at start (default `demo`) |
| `CXPILOT_ANTHROPIC_API_KEY` / `DATABASE_URL` | API | See [.env.example](../.env.example) |

## Pages
| Page | What it shows | Actions |
|---|---|---|
| Overview | Counts; the biggest recent rise with its chart and reviews; the next five; decisions waiting | Open an alert or a decision |
| Alerts | List beside the selected alert: now vs usual, quarterly chart, evidence; the statistics are under "How sure is this?" | Check for new alerts (as of a month); investigate with AI; dismiss |
| Topics & trends | Complaint shares for any category, product or period; monthly trend with counts on hover | none (read-only) |
| Launch Pulse | Pick a stored report: verdict, launch vs normal chart, all numbers with peer ranges; no-baseline and insufficient-data states; evidence | Build a report for a product, number of days, or replay date; investigate a worse-than-normal topic |
| Investigations | Decisions first. Summary, findings with citations, what we can't tell, what verification removed (under Details), reviews used | Ask a question; **approve or reject** the proposed action with your name |
| Actions | To do, resolved, rejected or overdue; history; evidence | Move through allowed statuses; set owner and due date (every change is logged) |
| Import reviews | Column mapping, counts, rejected rows with reasons | Upload a review export; import from Judge.me (off on the public demo) |

Overview ranks the open alerts from the last 12 months of data by complaints above the usual level: recent complaints minus what the baseline rate would give.

**Look:** colours and type come from [DESIGN.md](../DESIGN.md), set in `.streamlit/config.toml` (run Streamlit from the repository root so it is found) with a few additions in `frontend/assets/app.css`. Each page has its own address, such as `/alerts`.

## Endpoints
Everything below is scoped to a workspace and prefixed with `/workspaces/{ws}`, except `/health`, `/workspaces` and `/topics`.

| Method and path | Purpose |
|---|---|
| `GET /overview` | Dashboard counts |
| `GET /products`, `GET /reviews/search?q=` | Catalogue; hybrid evidence search |
| `GET /topics/summary`, `GET /topics/{topic}/trend` | Topic shares; monthly trend (filters: `product_id`, `category`, `date_from`, `date_to`) |
| `POST /alerts/run`, `GET /alerts`, `GET /alerts/{id}` | Run detection; list; detail with evidence |
| `POST /alerts/{id}/status`, `POST /alerts/{id}/investigate` | Dismiss or resolve; start an investigation (202) |
| `GET /launch-pulse/candidates`, `POST /launch-pulse`, `GET /launch-pulse[/{id}]`, `POST /launch-pulse/{id}/investigate` | Launch Pulse |
| `POST /investigations` (202), `GET /investigations[/{id}]`, `POST /investigations/{id}/decision` | Start, poll and decide |
| `GET /actions?status=&overdue=true`, `GET /actions/{id}`, `POST /actions/{id}` | Tracker; detail with history and allowed next statuses; change status, owner or due date |
| `POST /imports/csv` (multipart: `file`, optional `default_category`) | Import reviews |
| `POST /connectors/judgeme/sync` | Import a store's own Judge.me reviews ([details](automations.md#judgeme-connector)) |

**Investigations run in the background.** `POST` returns an id at once. Poll `GET /investigations/{id}` until the status is `awaiting_approval`, `completed`, `insufficient_evidence` or `failed`.

**Approving a proposed action** is only possible through `POST /investigations/{id}/decision`, so the LangGraph run records the decision. While it waits, the action endpoint refuses every status change with a 409. A rejected action can be approved later through `POST /actions/{id}`, by name.

**Invalid status changes** also return 409, with the reason.

## CSV format
**Required:**
- review text (`review_text`, `text`, `review`, `body`, `content`, `comment`)
- date (`review_date`, `date`, `created_at`, `timestamp`; ISO dates or Unix seconds or milliseconds)
- product (`product_id`, `sku`, `asin`, or `product_name`, `product`)

**Optional:**
- `rating` or `stars` (1–5)
- `title`
- `review_id`
- `brand`
- `category`
- `verified`
- `helpful_votes`
- `country`
- `url`
- `reviewer` or `author`: stored only as a hash and removed from the stored source row

**How rows are handled:**
- Rows with no text, an unreadable date, a rating outside 1–5, or that duplicate an earlier row in the same file are rejected, with the row number and the reason.
- Review ids are derived from the source id, or from the product, date and text. Re-uploading a file therefore inserts nothing new, and existing reviews are never overwritten.
- New reviews are cleaned and language-detected, then embedded and tagged with complaint topics in the same request.
- The limit is 50,000 rows per upload.
