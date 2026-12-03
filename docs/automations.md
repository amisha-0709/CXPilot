# Automations and connectors

All automations call the public HTTP API ([web_app.md](web_app.md)), never the database, and authenticate with `X-API-Key`.

The business rules live in the API, where they are tested. The workflows only schedule, deliver messages and log what they sent.

## n8n: overdue action reminders and escalation
**File:** `automations/n8n/overdue_action_escalation.json`

```
Weekdays 08:17 / Run manually → Config → GET /actions/overdue-report → Build messages → POST notify webhook → POST /actions/{id}/events
```

**Rules** (`backend/services/escalation.py`):
- **Overdue** means the action is approved, assigned, in progress or reopened, and its due date is before today.
- **Level:**
  - `reminder` while it is less than `escalate_after_days` days overdue (default 7);
  - `escalation` from then on.
- **`notify`** is false if the same level was already sent in the last 20 hours. A workflow that runs twice in a day does not spam anyone.
- **Audit trail:** after each message, the workflow logs `reminder_sent` or `escalated` (actor `n8n`) in the action's audit trail, and the next run reads it back.

## n8n: weekly new alerts digest
**File:** `automations/n8n/weekly_alerts_digest.json`

```
Mondays 07:43 / Run manually → Config → GET /alerts?status=open&created_since=<now − 7 days> → Build digest → POST notify webhook
```

- One message lists every new alert, with its counts, ratio and q-value.
- Nothing is sent when there are no new alerts.

**Verified** with n8n 2.48.4 (Node 24): both files were imported with `n8n import:workflow` and run with `n8n execute` against the live API, using a local webhook receiver.
- **Escalation workflow, first run:**
  - an escalation was sent for an unowned action 10 days overdue;
  - a reminder was sent for an action 3 days overdue;
  - both were logged in the audit trail (`escalated` / `reminder_sent`, actor `n8n`).
- **Escalation workflow, second run:** sent nothing, because the cooldown held.
- **Digest workflow:** reported the planted mock alert, with its counts.

**Setup** (both workflows):
1. In n8n: **Import from file**.
2. Create a **Header Auth** credential named *CXPilot API key*, with header `X-API-Key` and your `CXPILOT_API_KEY` as the value.
3. Edit the **Config** node:
   - `api_url`
   - `workspace`
   - `notify_webhook_url`: a Slack, Teams or Google Chat incoming webhook, or any URL that accepts `{"text": ...}`
   - `app_url`
4. Activate the workflow.

## Make: Google Drive CSV → CXPilot → Google Sheets log
**File:** `automations/make/drive_csv_import.blueprint.json`

```
Google Drive: watch folder → filter *.csv → Google Drive: download → HTTP: POST /imports/csv (multipart) → Google Sheets: add row
```

Every file dropped in the folder is imported, with the same validation, cleaning, embedding and tagging as an upload in the web app. The sheet gets one row per file with these columns:
- time
- file name
- HTTP status
- batch id
- inserted, skipped and rejected counts
- non-English count
- topic mentions

**Setup:**
1. In Make, **Create a new scenario → … → Import Blueprint**.
2. Connect Google Drive and Google Sheets.
3. Pick the folder and the spreadsheet. The sheet tab should be named `Imports`, with a header row.
4. In the HTTP module:
   - set the API URL and workspace;
   - store the API key in a Make keychain or data store, not inline.

**Status:** Make's blueprint format is not publicly specified, and no Make account was available, so this blueprint has **not been imported into Make**. Treat it as a starting point. The module chain and mappings above are the specification; if a module fails to import, rebuild it from them.

## Mock connector (labelled)
`backend/connectors/mock.py` implements the connector interface (`backend/connectors/base.py`) and generates deterministic synthetic earbud reviews:
- source `mock`;
- product names end in "(mock)".

There are two **planted** defects:

| Planted defect | Truth | What CXPilot reported |
|---|---|---|
| Nimbus Buds Pro: charging complaints 4% → 22% from March 2025 | emerging issue | **Alert in the May 2025 run** (the first run whose 3-month window is mostly post-defect): 15.8% (18/114) vs 3.4% (16/474), ×4.6, q = 0.0006. **No other alert fired** in 12 monthly runs (Oct 2024 – Sep 2025). |
| Nimbus Buds X2: 25% connectivity complaints in the first 120 days vs 5% for peers | launch issue | Launch Pulse flags the **1–3★ share** as worse than normal (44.5% vs 23.8%, q = 0.0003). It **misses the connectivity topic**: 28.9% vs 17.8%, q = 0.12, not significant. |

**Why the connectivity problem was missed.** The topic tagger also tags praise ("Easy to pair with my phone") as a connectivity complaint. That inflates the peers' rate from the true 5% to 18% and hides the difference.

The same praise-vs-complaint confusion shows up for comfort ("comfortable and stay in place") and noise ("noise isolation is better"). This scenario is now the regression test for the planned tagger-accuracy work.

Load it:
```bash
curl -X POST localhost:8000/workspaces/mock/connectors/mock/sync -H 'content-type: application/json' -d '{}'
python scripts/alerts.py --workspace mock scan --from 2024-10-01 --to 2025-09-01
python scripts/launch_pulse.py --workspace mock report mock-p-nimbus-x2
```

Live connectors, such as Trustpilot when a business account is available, implement the same `fetch()` interface and reuse `backend/services/ingest.py`.
