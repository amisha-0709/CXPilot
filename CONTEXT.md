# CXPilot — full project context

A single file that explains the whole project: what it is, how it is built, what every part does, the numbers measured, how to run and deploy it, and what is still open. Written for a new contributor, a reviewer, or an AI assistant picking up the work. Details live in `docs/`; this file links to them.

Written 27 December 2026, last checked 1 January 2027. For what works today, see [docs/STATUS.md](docs/STATUS.md).

---

## 1. What CXPilot is

**One line:** AI-assisted customer-experience intelligence and product-quality monitoring for consumer electronics. It turns English customer reviews into evidence-backed insights, emerging-issue alerts, Product Launch Pulse reports and trackable actions.

**The problem.** Product and CX teams at electronics brands read 1–2★ reviews by hand, tag them in spreadsheets, and notice defects late. Enterprise tools (Wonderflow, unitQ, Chattermill: roughly $25–30k a year) are too expensive for small brands. Seller tools (Shulex VOC: about $79–299 a month) are Amazon-only and shallow.

**What CXPilot does differently** (the hypotheses from the research report):
1. **Launch Pulse:** a product's first N days compared with *normal for its category at the same age*, with explicit sample-size rules and "no baseline" states.
2. **Closed loop:** issue → AI investigation with cited evidence → **human-approved** action → owner and due date → audit trail → escalation.
3. **Open, checkable methods:** every alert stores its test inputs (counts, p, q, number of tests, tagger version) so anyone can recheck it by hand.

**Kind of project:** an academic or portfolio MVP. No login, no paid hosting. User interviews were **not** carried out (see §18).

**Live demo:** https://cxpilot.streamlit.app/ (free Streamlit Community Cloud, no login).

**Repository:** `amisha-0709/CXPilot` on GitHub (the old lowercase `amisha-0709/cxpilot` URL redirects).

---

## 2. Feature status

| Area | Status |
|---|---|
| Unified review and product schema (Pydantic) | Done, tested |
| Amazon Reviews 2023 sample builder (product selection, sampling, cleaning, language ID, quality flags) | Done, tested |
| Postgres 16 + pgvector storage, workspace isolation, import provenance (Alembic) | Done, tested |
| Evidence retrieval: passage embeddings, hybrid vector + keyword search, cross-encoder rerank | Done, tested |
| LangGraph investigation: plan → retrieve → analyze → verify → human approval (Postgres checkpoints) → action + audit trail | Done, tested with fake LLMs; run end to end with the Claude API (`claude-haiku-5-5`) |
| Complaint topics (20 topics, fine-tuned sentence encoder), monthly trends | Done, tested; held-out micro F1 **0.67** (was 0.58) |
| Emerging-issue alerts (Fisher exact test, Benjamini–Hochberg, minimum-n rules, episodes) | Done, tested, replayed on demo and mock data |
| Launch Pulse (age-matched peers, ok / no_baseline / insufficient_data) | Done, tested, run on demo and mock data |
| FastAPI HTTP API (API-key auth) + Streamlit web app (7 pages) | Done; API tested, UI checked by hand |
| CSV import (column aliases, per-row rejection reasons, idempotent, embeds + tags) | Done, tested |
| Automations: n8n overdue-action escalation and weekly alert digest (run end to end); Make Drive → import → Sheets blueprint (not imported into Make) | Done ([docs/automations.md](docs/automations.md)) |
| Mock connector with planted defects (ground truth) | Done, tested |
| Judge.me import: a store's own reviews through the official API | Done; tested against a fake server shaped like the official API spec, **not yet run on a real store** ([docs/automations.md](docs/automations.md#judgeme-connector)) |
| Other live connectors (Trustpilot etc.) | Not started |
| Free public deployment | Live on Streamlit Community Cloud |

There are 150 tests (`pytest`), all passing.

---

## 3. Architecture

A modular monolith: one Python codebase, one Postgres database.

```
                 ┌────────────────────── Streamlit web app (frontend/streamlit_app.py)
                 │                         uses only the HTTP API
n8n / Make ──────┼──► FastAPI (backend/api/main.py, X-API-Key) ──► services (backend/services/*)
curl ────────────┘                                                  │
                                                                    ├─► Postgres 16 + pgvector
                                                                    ├─► intelligence (embeddings, reranker, topic tagger)
                                                                    └─► LangGraph investigations (background tasks, Postgres checkpointer)
                                                                              └─► LLM (Claude API or OpenRouter)
```

**Rules that hold everywhere:**
- **Workspace isolation.** `workspace_id` is part of every primary and foreign key, and every service function takes it as a required argument. The demo has two workspaces: `demo` (Amazon data) and `mock` (synthetic data with planted defects).
- **The UI never touches the database.** Anything the UI does, an automation can also do through the API.
- **Original review text is never overwritten.** Loads are idempotent (`ON CONFLICT DO NOTHING`), and every load is recorded in `import_batches`.
- **The LLM never decides numbers or evidence.** Statistics are computed in SQL and Python. The LLM writes prose that is verified against those statistics and the cited text.
- **Humans approve actions.** The investigation pauses with `interrupt()`, and only a named reviewer's decision resumes it.

### Tech stack
| Layer | Choice |
|---|---|
| Language | Python 3.12 |
| Database | Postgres 16, pgvector 0.6 (HNSW index), full-text `tsvector` (GIN index) |
| ORM and migrations | SQLAlchemy 2, Alembic (migrations 0001–0006) |
| Retrieval embeddings | `sentence-transformers/all-MiniLM-L6-v2` (384-d) |
| Reranker | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| Topic tagger | `BAAI/bge-small-en-v1.5`, fine-tuned (HF repo `ammu0709/cxpilot-topic-tagger`) |
| Language ID | Lingua (12 candidate languages) + English-word check for short text, else `und` |
| Statistics | SciPy (Fisher exact), own Benjamini–Hochberg |
| Agents | LangGraph ≥1.0, `langgraph-checkpoint-postgres`, LangChain chat models (`langchain-anthropic`, `langchain-openai`) |
| API | FastAPI + Uvicorn |
| UI | Streamlit |
| Automations | n8n (JSON workflows), Make (blueprint) |
| Hosting | Streamlit Community Cloud + `pgserver` (pip-installed Postgres), Hugging Face dataset for the DB snapshot |

---

## 4. Repository map

```
README.md                        overview, status table, quick start
CONTEXT.md                       this file
Dockerfile, .dockerignore        single-container alternative deployment
alembic.ini, requirements.txt    root dependencies (CPU torch from download.pytorch.org)

backend/
  config/settings.py             env-driven settings (DB URL, API key, models, LLM provider)
  schemas/review.py              Pydantic Product and Review (the unified schema)
  database/
    models.py                    SQLAlchemy tables (see §6)
    session.py                   engine + session_scope()
    migrations/versions/0001…0006
  ingestion/
    datasets/amazon_reviews_2023.py   streaming builder for the Amazon sample
    csv_import.py                CSV parsing, column aliases, validation (max 50,000 rows)
    text_cleaning.py             strips <br />, HTML, [[VIDEOID:…]]
    language_detection.py        Lingua wrapper with the `und` class
  intelligence/
    chunking.py                  reviews → 1–3-sentence passages (target 45, max 80 words)
    sentences.py                 sentence splitter used by the tagger
    embeddings.py                MiniLM embedder (batch 32)
    reranking.py                 cross-encoder reranker
    aspects.py                   20-topic complaint taxonomy (topics-v1)
    topic_tagger.py              TopicTagger, EncoderScorer, LinearScorer, load_tagger()
    topic_model.json             saved head, thresholds, pinned encoder revision, metrics
  services/
    review_store.py              load_batch, embed_missing, search_reviews (hybrid + RRF + rerank)
    ingest.py                    shared load → embed → tag path (CSV and connectors)
    topics.py                    tag_workspace, topic_summary, monthly_trend
    alerts.py                    windows, Fisher test, BH, rules, episodes, evidence
    launch_pulse.py              launch dates, peers, two-sided Fisher, verdicts
    actions.py                   action state machine + audit events
    escalation.py                overdue report for n8n (reminder / escalation, 20 h cooldown)
    scope.py                     investigation scope helpers
  agents/
    graph.py                     LangGraph investigation graph and verifier
    investigation.py             start / resume / show helpers
    llm.py                       provider selection, structured output, retries
    schemas.py                   plan / analysis / action Pydantic schemas
  connectors/
    base.py                      Connector protocol (fetch → ConnectorBatch)
    mock.py                      synthetic earbuds with planted defects
    judgeme.py                   a store's own reviews from the Judge.me API
  api/
    main.py                      FastAPI app and all routes (see §11)
    services.py                  background-task wiring
  tests/                         150 tests (see §13)

frontend/streamlit_app.py        7-page web app (calls the API only)
frontend/assets/                 logo, icon and small CSS additions
.streamlit/config.toml           web app theme (values from DESIGN.md)

scripts/
  build_amazon_sample.py         build the demo sample (about 40 min, streams about 35 GB)
  load_sample.py                 load into Postgres and embed; ad-hoc search
  topics.py                      tag / summary / trend
  alerts.py                      run / scan / list / show / investigate / dismiss
  launch_pulse.py                candidates / report / show / investigate
  investigate.py                 ask / resume with approve or reject / show
  label_topics.py                Claude-labels passages and sentences (silver labels)
  evaluate_topics.py             tagger evaluation (split, report, mock check)
  evaluate_hinglish.py           how many complaints are found in mixed Hindi-English reviews, also after translation
  translate_reviews.py           translate the Hindi reviews a workspace already has (TRANSLATE_HINDI)
  train_topic_encoder.py         fine-tune, evaluate, publish the topic encoder
  export_demo_db.sh              pg_dump → deploy/data/cxpilot.dump
  publish_cloud_snapshot.py      dump → pgserver data dir → pgdata.tar.gz → HF dataset

deploy/
  streamlit_cloud/streamlit_app.py    cloud entry point (boots Postgres, API, then the UI)
  streamlit_cloud/requirements.txt    CPU torch + pgserver pins for Streamlit Cloud
  build_db.sh, start.sh               used by the Dockerfile

automations/
  n8n/overdue_action_escalation.json
  n8n/weekly_alerts_digest.json
  make/drive_csv_import.blueprint.json

datasets/manifests/amazon_reviews_2023.json   reproducible record of the demo data
datasets/processed/…                           built sample (git-ignored)
data/eval/, data/models/                       silver labels and local model copies (git-ignored)

docs/                            per-area documentation (see §19)
```

---

## 5. Data

### 5.1 Demo data: Amazon Reviews 2023 (research use only)
- **Source:** McAuley Lab, UC San Diego. Its authors assign **no licence** and describe it as being for research. So CXPilot uses it only for research and non-commercial demos, and **never commits or redistributes raw reviews**. Only the build script and manifest are in git. Amazon is never scraped.
- **Segments (8):** laptops, tablets, headphones, smartwatches, computer peripherals, smartphones, phone chargers, home appliances. These are whole units; accessories, parts and renewed items are excluded.
- **Selection:** the 20 most-reviewed products per segment (at least 300 ratings). Each is down-sampled to about 1,500 reviews with a deterministic hash, so reruns give the same sample and every period is represented proportionally.
- **What is loaded (`demo` workspace):**

| Segment | Products | Reviews |
|---|---|---|
| phone_chargers | 20 | 29,740 |
| home_appliances | 20 | 27,063 |
| headphones | 20 | 23,691 |
| smartwatches | 20 | 19,684 |
| tablets | 20 | 18,660 |
| laptops | 20 | 16,397 |
| computer_peripherals | 20 | 14,381 |
| smartphones | 20 | 5,270 |
| **Total** | **160** | **154,886** (135,693 English) |

- **Dates:** March 2007 to September 2023. The data is **historical**, so alerts and Launch Pulse run in replay mode with an explicit `--as-of`.
- **Passages:** 359,315 in `demo`, of which the 325,581 English passages are tagged with topics (187,809 topic mentions).

### 5.2 Mock data (`mock` workspace, labelled ground truth)
- `backend/connectors/mock.py` generates deterministic synthetic earbud reviews. The source is `mock`, and product names end in "(mock)".
- 5 products, 2,621 reviews, Jan 2024 – Aug 2025, category `mock_earbuds`.
- **Planted defects:**
  1. **Nimbus Buds Pro:** charging complaints rise from 4% to 22% from March 2025 (an emerging issue).
  2. **Nimbus Buds X2:** 25% connectivity complaints in its first 120 days, against 5% for its peers (a launch issue).
- All other topic rates are the same for every product, so anything else that fires is a false positive.
- Load it with `POST /workspaces/mock/connectors/mock/sync`.

### 5.3 Unified schema (`backend/schemas/review.py`)
**Review:**
- Identity and source: `review_id` (deterministic hash), `source_review_id`, `source`, `source_url`, `source_payload` (JSON).
- Text: `review_text` (original, unmodified), `review_text_clean`, `review_title`.
- Review facts: `rating` (1–5), `review_date`, `verified_purchase`, `helpful_votes`, `word_count`.
- Product: `product_id`, `product_name`, `brand`, `product_category`, `product_model`, `product_version`.
- Language and place: `country` (only when the source gives it, never inferred), `language` (ISO 639-1 or `und`), `language_confidence`.
- Reviewer: `reviewer_hash` (pseudonymised; raw ids are never stored).
- Quality and provenance: `quality_flags` (`empty_text`, `short_text`, `non_english`, `language_undetermined`, `duplicate_text_same_reviewer`), `imported_at`, `import_batch_id`, `workspace_id`.

**Product:**
- Identity and source: `product_id`, `source`, `source_product_id`.
- Description: `product_name`, `brand`, `product_category`, `source_category_path`, `product_model`.
- `first_available_date`: the launch-date proxy.
- Ratings: `source_average_rating`, `source_rating_count`, `source_review_records`.

### 5.4 Measured data facts (research phase, Amazon Appliances sample)
- 72.4% of reviews are 5★, so the complaint signal is sparse.
- 11.8% have 3 words or fewer.
- Lingua mislabels short English text (for example "Perfect fit" → Latin). Real non-English text is about 1%. This led to the minimum-length and confidence rules and the `und` class. Those rules lost one in six short complaints, so short text with clear English words now counts as English (`docs/data_sources.md`).
- Only about 50 products ever reach 30 or more reviews in a quarter, so product-level alerts work only for popular products. Category-level aggregation covers the rest.

---

## 6. Database schema (Postgres 16 + pgvector)

| Table | Primary key | Purpose |
|---|---|---|
| `workspaces` | workspace_id | Tenant boundary |
| `import_batches` | (workspace_id, import_batch_id) | Provenance: source, row counts, summary JSON, status |
| `products` | (workspace_id, product_id) | Product metadata, segment, first-available date |
| `reviews` | (workspace_id, review_id) | Unified review schema |
| `review_chunks` | (workspace_id, review_id, chunk_index) | Passage text, offsets, `embedding vector(384)` (HNSW), `text_tsv` (GIN) |
| `topic_mentions` | (workspace_id, review_id, chunk_index, topic) | Topic score and tagger_version |
| `alerts` | (workspace_id, alert_id) | Every test input (see §9.3), status, investigation_id, evidence ids, last_significant_as_of |
| `launch_reports` | (workspace_id, report_id) | Launch Pulse report with all counts, rules and tagger version |
| `investigations` | (workspace_id, investigation_id) | Question, scope, status, result JSON, evidence ids, model |
| `actions` | (workspace_id, action_id) | Title, description, department, owner, priority, next step, status, due date, evidence |
| `action_events` | event_id | Audit trail: event type, from/to status, actor, notes |
| `checkpoint_*` | (LangGraph) | Paused investigation state, for resuming later |

**Migrations:**
- `0001`: core tables.
- `0002`: investigations and actions.
- `0003`: topic mentions and alerts.
- `0004`: launch reports.
- `0005`: alert episodes (`last_significant_as_of`).
- `0006`: Hindi translation (`reviews.translated_by`, `review_chunks.text_en`). `ReviewRecord.analysed` decides which reviews count.

---

## 7. Ingestion

### 7.1 Amazon sample
```bash
python scripts/build_amazon_sample.py                     # full build, about 40 min
python scripts/build_amazon_sample.py --max-lines 200000  # quick dev sample
python scripts/load_sample.py                             # load + embed passages
```
The build writes `products.parquet`, `reviews.parquet` and `import_summary.json`, all git-ignored.

### 7.2 CSV import (`backend/ingestion/csv_import.py`, `POST /imports/csv`)
**Required columns:**
- review text, under any of these names: `review_text`, `text`, `review`, `body`, `content`, `comment`;
- date, under `review_date`, `date`, `created_at` or `timestamp` (ISO, or Unix seconds or milliseconds);
- product, under `product_id`, `sku`, `asin`, `product_name` or `product`.

**Optional columns:**
- `rating` or `stars`, `title`, `review_id`;
- `brand`, `category`;
- `verified`, `helpful_votes`, `country`, `url`;
- `reviewer` or `author`, which is stored only as a hash.

**Validation:** a row is rejected, with its row number and reason, if it has:
- no text;
- an unreadable date;
- a rating outside 1–5;
- the same content as an earlier row in the same file.

**Idempotent loads:** review ids are derived from the source id, or else from product, date and text, so re-uploading a file inserts nothing new.

**Processing:** new rows are cleaned, language-detected, chunked, embedded and topic-tagged in the same request.

**Limit:** 50,000 rows per upload.

### 7.3 Connectors
- `backend/connectors/base.py` defines `Connector.fetch(workspace_id, since, until, import_batch_id) -> ConnectorBatch`.
- Every source goes through `backend/services/ingest.py`, the same load → embed → tag path as CSV.
- Two connectors exist: the mock, and Judge.me (`backend/connectors/judgeme.py`), which reads a store's own reviews with its private API token. The token is used for one request and never stored. No customer names, emails, phone numbers or IP addresses are stored. Details: [docs/automations.md](docs/automations.md#judgeme-connector).

---

## 8. Retrieval (evidence search)

```
question ─► filters (workspace, product, segment, dates, rating, language)
        ├─► vector search over passages (MiniLM, cosine, HNSW)
        └─► keyword search over passages (stemmed terms weighted by rarity)
                    │  reciprocal rank fusion (k = 60) → best passage per review
                    ▼
            cross-encoder rerank → relevance score per passage
```

**Decisions and why** (measured on a 10,336-review dev sample):
- **Passages, not whole reviews.** A single complaint in a long review was diluted (about 0.28 similarity). Passages also give exact excerpts with character offsets.
- **MiniLM over bge-small for retrieval.** Quality was similar and MiniLM is about 2× faster (289 vs 153 passages/s on 4 CPU cores).
- **Hybrid search.** Vector search alone confused "battery drains" with water drains.
- **Rare terms weigh more.** Keyword terms found in more than 20% of the filtered passages are ignored, so "laptop" inside the laptop segment doesn't count.
- **Cross-encoder rerank** of 40 candidates takes 0.3–0.7 s and moves the real complaints to the top. A strongly negative score means the passage is not about the query.

**Limits:**
- Retrieval finds passages *about* a topic; it does not count complaints (that is the tagger's job).
- Retrieval quality was judged by inspection; there is no labelled retrieval benchmark yet.

---

## 9. Analytics

### 9.1 Complaint topics and the tagger

#### The 20 topics (`backend/intelligence/aspects.py`, taxonomy `topics-v1`)
A passage is tagged only when it **reports a problem**. "Battery lasts all day" is not a battery complaint. One passage can have several topics.

| Key | Label | Meaning |
|---|---|---|
| `stopped_working` | Stopped working / early failure | Worked at first, then failed, died or broke |
| `dead_on_arrival` | Defective or damaged on arrival | Did not work out of the box, damaged, used, missing parts |
| `battery` | Battery life | Drains fast, does not hold charge, degrades |
| `charging` | Charging problems | Will not charge, slow charging, faulty port, cable or charger |
| `connectivity` | Connectivity / pairing | Bluetooth or WiFi drops, fails to pair, unstable |
| `noise` | Noise | Loud, grinding, buzzing, rattling, high-pitched |
| `sound_quality` | Sound / microphone quality | Tinny, distorted, static, low volume, poor mic |
| `display` | Screen / display | Dim, cracked, dead pixels, flicker, unresponsive touch |
| `performance` | Slow / freezing / crashes | Lag, freezes, crashes, restarts |
| `software` | App / software / updates | Buggy app or firmware, missing features, updates broke things |
| `comfort_fit` | Comfort / fit | Uncomfortable, hurts, falls out, does not fit |
| `build_quality` | Build quality | Cheap, flimsy; parts crack, peel, snap |
| `leaks` | Leaks / water | Leaks water or liquid |
| `overheating` | Overheating / burning | Too hot, burnt smell, melts, sparks |
| `core_function` | Does not do its main job well | Ice does not form, does not cool or heat, does not suction or track |
| `accuracy` | Inaccurate sensors / tracking | Heart rate, steps, sleep, GPS or temperature wrong |
| `support_warranty` | Customer support / warranty / returns | Service, warranty, replacement or return problems |
| `setup_usability` | Setup / ease of use | Hard to set up, confusing, poor instructions |
| `not_as_described` | Not as described / misleading listing | Wrong specs or item, fake or misleading claims |
| `value` | Price / value | Overpriced, not worth the money |

#### The tagger: version `encoder-bge-small-en-v1.5-e5-n12302`
1. Each passage is split into sentences.
2. Each sentence goes through a **fine-tuned encoder**, `BAAI/bge-small-en-v1.5` (33M parameters).
   - It uses mean pooling and a maximum length of 96 tokens.
   - A linear head has one output per topic, plus an auxiliary "any problem" output used only in training.
3. Each topic has its own threshold. A passage gets a topic when **any** of its sentences reaches the threshold.

**Training recipe** (`scripts/train_topic_encoder.py`):
- 5 epochs, batch 32.
- AdamW: encoder learning rate 5e-5, head 1e-3; 6% warm-up, then linear decay; gradient clip 1.0.
- Loss: binary cross-entropy weighted toward rare topics (positive weight `(1−p)/p`, capped at 30).

**Thresholds are count-calibrated:**
- On labelled passages the model did not train on, each topic tags as many passages as the labels contain.
- The final model is trained on all labels. Its thresholds are matched so that, on 20,000 unlabelled demo passages, each topic is tagged as often as by the evaluated model.

**Hosting:**
- The encoder lives in the HF model repo `ammu0709/cxpilot-topic-tagger`, pinned by revision `9572264369c514302f7a36673b98105a5daf2541` in `topic_model.json`.
- The head and thresholds live in `topic_model.json` in git.
- Same version in, same tags out.

**Speed:** about 340 sentences/s on 4 CPU cores. A full demo retag takes 35 minutes. The 130 MB encoder downloads on first use.

#### How it was measured
1. **Silver labels.** Claude (`claude-haiku-5-5`) labelled 5,972 random passages, 60% from 1–3★ reviews and 40% from 4–5★ (`scripts/label_topics.py`). It then labelled them **sentence by sentence**: 12,302 sentences. The labels contain review text, so they stay in git-ignored `data/eval/`.
2. **Split by review** (`md5(review_id) % 5 < 2`):
   - 40% held out (2,395 passages);
   - of the rest, 80% trains the evaluated model and 20% sets its thresholds.
3. **Ceiling.** Claude's two labelling passes agree with each other at micro F1 **0.82**. That is a rough upper limit for any tagger trained on these labels.

| Tagger | Micro F1 | Macro F1 | Held-out 4–5★ flagged (labels: 18.7%) | Mock: praise tagged / unplanted topics per 100 |
|---|---|---|---|---|
| Seed-phrase similarity | 0.38 | 0.38 | — | — |
| Logistic regression on MiniLM passage embeddings | 0.52 | 0.51 | — | 84% / — |
| MiniLM sentence heads + complaint gate (previous) | 0.58 | 0.57 | 24.0% | 0% / 6.3 |
| **Fine-tuned bge-small (current)** | **0.67** (P 0.68, R 0.66) | **0.67** | **18.8%** | **0% / 0.0** |

**Models compared on the same split** (micro F1):

| Model | Micro F1 |
|---|---|
| Frozen MiniLM + linear heads | 0.57 |
| Frozen mpnet-base + linear heads | 0.59 |
| Frozen bge-small + linear heads | 0.62 |
| Fine-tuned MiniLM | 0.64 |
| Fine-tuned bge-small | 0.67 |

**Per-topic F1** (held out):

| F1 range | Topics |
|---|---|
| Best | charging 0.83 |
| 0.72–0.76 | stopped working, support, connectivity, noise, accuracy, leaks |
| 0.66–0.68 | battery, overheating, value, display, performance |
| Weakest, 0.52–0.63 | dead on arrival, comfort, sound, build, setup, not as described, software, core function |

**Mock ground truth:** all 5 planted topics are found with precision and recall 1.00. No praise-only review is tagged, and no unplanted topic appears.

**Caveats:**
- The labels come from an LLM, not people.
- The model choices were made while looking at held-out scores, so the reported F1 is slightly optimistic.
- Treat topic shares as relative signals, comparable within one tagger version.

### 9.2 Trends (`backend/services/topics.py`)
- `topic_summary` gives topic shares for a scope.
- `monthly_trend` gives, for each month, the reviews mentioning a topic out of all analysed reviews in scope.
- Counts are per review: a review counts once, however many of its passages mention the topic.
- Months with no reviews are gaps. The CLI marks months with fewer than 30 reviews as unreliable.

### 9.3 Emerging-issue alerts (`backend/services/alerts.py`)
A run *as of* a month tests every (product or category) × topic pair.

**Windows:**
- recent: the 3 months before `as_of`;
- baseline: the 12 months before that.

**Test:** a **one-sided Fisher exact test** of mentions vs non-mentions, recent vs baseline.

**Multiple testing:** **Benjamini–Hochberg** with q ≤ 0.05, across every pair in the run (about 1,000 or more pairs).

**Minimum data:** at least 60 recent and 120 baseline reviews in the scope. Pairs below this are counted as *insufficient data*, never as "no issue".

**Minimum effect:** at least 8 recent mentions and a rate ratio of at least 1.5 (with +0.5 smoothing).

**Episodes:** an issue last significant in the previous 3 months is *continuing*. It gets no new alert, and its `last_significant_as_of` moves forward.

**What each alert stores:** counts, rates, ratio, p, q, number of tests, test name, tagger version and up to 8 evidence reviews.

**Alert statuses:** `open` → `investigating` (an investigation was started) / `dismissed` / `resolved`.

**Results with the current tagger:**
- **Demo replay** (`scan --from 2021-01-01 --to 2023-09-01`, 33 monthly runs):
  - 84 new alerts, 35 of them reported as continuing in later runs;
  - stopped working is the most common topic (29), then charging and support (8 each).
- **Example:** `ALR-202110-d4a537f9`, the AGLUCKY ice maker *stopped working*.
  - 20.7% (40/193) in Jul–Sep 2021 vs 9.6% (30/312), ×2.1, q = 0.042.
  - It is caught 3 months earlier than the older taggers' `ALR-202201-a8c474ad`. That older alert is kept because investigation `INV-885103f09a` is linked to it.
- **Alert counts by tagger:** passage-level 79, sentence + gate 91, fine-tuned encoder 84.
- **Mock replay** (Oct 2024 – Sep 2025), 3 alerts, all caused by the planted defects:
  - Nimbus Buds Pro charging, May 2025: 21.9% (25/114) vs 5.7% (27/474), ×3.8, q = 0.00008. The counts equal the planted ground truth exactly.
  - Category connectivity, May 2025: caused by the X2 launch.
  - Category charging, June 2025: caused by the Pro defect.

### 9.4 Product Launch Pulse (`backend/services/launch_pulse.py`)
**Question:** how did customers react in a product's first N days (default 90), compared with normal for its category *at the same age*?

**Peers:** the other products in the same category, each measured over **its own** first N days. A peer must have a complete window and at least 30 reviews in it.

**Launch date:** the listing's `first_available_date`. If that is missing, or reviews start more than 30 days before it, the first review date is used. The report says which one it used.

**Report states:**
- `ok`: at least 30 launch reviews and at least 3 peers.
- `no_baseline`: enough launch reviews but fewer than 3 peers; only launch figures are shown.
- `insufficient_data`: fewer than 30 launch reviews.

**Metrics:**
- the share of 1–3★ reviews;
- the share of reviews mentioning each topic;
- the average rating, for context only.

**Test:** a two-sided Fisher exact test of the launch against the pooled peers, with Benjamini–Hochberg across the report's metrics. The per-peer min, median and max are shown next to the pooled rate.

**Verdicts:**
- **worse:** q ≤ 0.05, ratio ≥ 1.5 and at least 5 mentions. Up to 5 evidence reviews are attached.
- **better:** q ≤ 0.05 and ratio ≤ 1/1.5.
- **in line:** everything else.

**Replay:** `--as-of` shows the report part-way through the window, and the peers are measured at the same age.

**Results:**
- **TOZO T12 earbuds** (`LP-16d199f3b0`): `ok`, nothing flagged; comfort/fit 13.4% vs 13.5%.
  - The first, passage-level tagger falsely flagged comfort/fit (42.3% vs 25.6%).
  - Its investigation `INV-a6e9aae085` found praise being counted as complaints.
- **Popglory smartwatch** (`LP-4c3e9e0d6e`): better than normal on battery (4.5% vs 25.9%, q = 1.2e-06) and on app/software (9.0% vs 21.9%).
- **Google Pixel 4a** (`LP-6bcf18c2a5`): `no_baseline`, because only 2 smartphone peers qualify.
- **Mock Nimbus Buds X2** (`LP-ca1ee86edc`): connectivity is **worse**, 27.3% (35/128) vs 5.7% (22/387), ×4.7, q = 8.9e-09. The 1–3★ share is also worse (44.5% vs 23.8%).
  - The first tagger missed this defect, because praise like "Easy to pair" inflated the peers' rate to 18%.

---

## 10. AI investigation workflow (LangGraph, `backend/agents/graph.py`)

```
start → plan → retrieve ─┬─(no relevant evidence)→ insufficient ──────────────┐
                         └→ analyze → verify ─┬─(no action)───────────────────┤
                                              └→ propose → approval ⏸ → apply → finalize
```

| Node | Kind | What it does |
|---|---|---|
| start | SQL | Creates the `investigations` row (idempotent) |
| plan | LLM, structured output | 1–3 search phrases, segment, products, dates, rating focus. Unknown ids are discarded; explicit user filters win. |
| retrieve | Python + SQL | Computes deterministic scope statistics (count, products, dates, rating distribution, share of 1–3★), plus the same for the baseline window and the change between them when the scope has `baseline_from`. Runs hybrid search + rerank per phrase and drops low-relevance hits. Picks evidence round-robin, skipping near-duplicates (≥60% word overlap). Labels evidence E1…En. |
| insufficient | Python | Says there is no evidence; no LLM analysis runs |
| analyze | LLM | Writes a summary, findings citing evidence labels, uncertainty and an optional internal action |
| verify | Python | Drops findings with missing or invented citations, and numbers not found in the STATS block or the cited text. Percentages must match computed shares. Drops the action if nothing verified supports it. Removes unsupported number sentences from the summary and uncertainty text. |
| propose | SQL | Creates the action as `pending_approval` and logs a `proposed` event |
| approval | `interrupt()` | Pauses; state is checkpointed in Postgres |
| apply | SQL | Records the reviewer's approve or reject decision |
| finalize | SQL | Stores the plan, scope, statistics, evidence, analysis, verification report and decision |

**Guarantees** (all tested):
- **No fabricated evidence:** citations map back to real review ids.
- **No unsupported numbers:** the verifier removes them.
- **Human approval only:** approval happens through `Command(resume=…)` with a named reviewer. While it waits, the action endpoint refuses every status change with a 409. After a rejection, a named person can still approve the action itself.
- **Prompt-injection hardening:** review text sits in a delimited "untrusted" block, the model has no tools, and outputs are schema-validated.
- **Resumable:** the run can be resumed from another process later, and the LLM is not called again on resume.
- **Workspace isolation:** the thread id includes the workspace.
- **Retries:** timeouts, rate limits and provider 5xx errors are retried 3 times; other errors fail immediately and the run is marked `failed`.

**Alert and Launch Pulse hand-off.** "Investigate" starts a run with a fixed scope and passes the signal numbers as `STATS.signal`. The analyst may quote them, and it says whether the evidence supports them. Alerts also set the scope's `baseline_from`, so STATS includes review counts and ratings for the alert's baseline window (`STATS.baseline`) and the differences (`STATS.change`).

**Investigation statuses:** `running`, `awaiting_approval`, `completed`, `insufficient_evidence`, `failed`.

**Action lifecycle** (`services/actions.transition`, every change audited):
```
pending_approval → approved | rejected
approved → assigned → in_progress → resolved → reopened
rejected → approved              (only way on from a rejection; no work without a logged approval)
```

**LLM providers** (`backend/agents/llm.py`, `backend/config/settings.py`):
- **Claude API** (`langchain-anthropic`), used when `CXPILOT_ANTHROPIC_API_KEY` or `ANTHROPIC_API_KEY` is set. The default model is `claude-haiku-5-5`; change it with `ANTHROPIC_MODEL`.
- **OpenRouter or any OpenAI-compatible endpoint** (`langchain-openai`), used otherwise. Set `LLM_BASE_URL`, `LLM_MODEL` (default `anthropic/claude-haiku-5.5`) and `LLM_API_KEY`.
- `LLM_PROVIDER=anthropic|openrouter` forces one.
- `LLM_ENABLED=false`: new investigations return 503. The public demo runs this way.

**Stored investigations in the demo database:**

| Id | Status | Subject |
|---|---|---|
| INV-ecceedffd0 | completed | Ice makers; action approved |
| INV-9426868dfc | completed | Ice makers; action approved |
| INV-b9dd573b09 | failed | Ice makers (a failed run, kept) |
| INV-885103f09a | awaiting_approval | Stopped working, from alert ALR-202201-a8c474ad |
| INV-a6e9aae085 | completed | TOZO comfort/fit, from Launch Pulse |
| INV-276db916ce | awaiting_approval | Mock charging (`mock` workspace) |
| INV-82bf28cade | awaiting_approval | Mock charging, from the Pro alert (`mock` workspace) |

Each `-A1` id is that investigation's proposed action.

---

## 11. HTTP API (`backend/api/main.py`)

**Auth:** the `X-API-Key` header must equal `CXPILOT_API_KEY`. If the variable is unset there is no auth (local development only).

**Docs:** interactive docs at `/docs`.

**Unscoped:** `GET /health`, `GET /workspaces`, `GET /topics`.

**Everything else** is under `/workspaces/{ws}`:

| Method and path | Purpose |
|---|---|
| `GET /overview` | Dashboard counts (open alerts, approvals waiting, open and overdue actions, latest alerts) |
| `GET /products` | Product catalogue |
| `GET /reviews/search?q=` | Hybrid evidence search |
| `GET /topics/summary` | Topic shares (filters: `product_id`, `category`, `date_from`, `date_to`) |
| `GET /topics/{topic}/trend` | Monthly trend |
| `POST /alerts/run` | Run detection as of a month |
| `GET /alerts`, `GET /alerts/{id}` | List (filters include `status`, `created_since`); detail with evidence |
| `POST /alerts/{id}/status` | Dismiss or resolve |
| `POST /alerts/{id}/investigate` | Start an investigation (202) |
| `POST /investigations` | Start an investigation (202, runs in the background) |
| `GET /investigations`, `GET /investigations/{id}` | List; poll until done |
| `POST /investigations/{id}/decision` | Approve or reject the proposed action (the only way while it waits) |
| `GET /actions?status=&overdue=true`, `GET /actions/{id}` | Tracker; detail with history and allowed next statuses |
| `POST /actions/{id}` | Change status, owner or due date (409 on invalid moves) |
| `GET /actions/overdue-report` | For n8n: reminder or escalation level and whether to notify |
| `POST /actions/{id}/events` | For n8n: log `reminder_sent` or `escalated` |
| `GET /launch-pulse/candidates`, `POST /launch-pulse`, `GET /launch-pulse[/{id}]` | Launch Pulse |
| `POST /launch-pulse/{id}/investigate` | Investigate one topic from a report (202) |
| `POST /connectors/mock/sync` | Load the mock connector |
| `POST /connectors/judgeme/sync` | Import a store's Judge.me reviews (`shop_domain`, `api_token`, optional `category`, `brand`, `since`, `until`) |
| `POST /imports/csv` | Multipart `file`, optional `default_category` |

---

## 12. Web app (`frontend/streamlit_app.py`)

There are 7 pages. The app uses only the API.

| Page | Shows | Actions |
|---|---|---|
| Overview | Counts; the biggest recent rise with its chart and reviews; the next five; decisions waiting | Open an alert or a decision |
| Alerts | List beside the selected alert: now vs usual, quarterly chart, evidence; the statistics are under "How sure is this?" | Check for new alerts (as of a month); investigate with AI; dismiss |
| Topics & trends | Complaint shares for any category, product or period; monthly trend with counts on hover | none (read-only) |
| Launch Pulse | Pick a stored report: verdict, launch vs normal chart, all numbers with peer ranges; no-baseline and insufficient-data states; evidence | Build a report for a product, number of days, or replay date; investigate a worse-than-normal topic |
| Investigations | Decisions first. Summary, findings with citations, what we can't tell, what verification removed (under Details), reviews used | Ask a question; **approve or reject** the proposed action with your name |
| Actions | To do, resolved, rejected or overdue; history; evidence | Move through allowed statuses; set owner and due date (every change is logged) |
| Import reviews | Column mapping, counts, rejected rows with reasons | Upload a CSV; import from Judge.me (off on the public demo) |

**UI variables:**
- `CXPILOT_API_URL` (default `http://localhost:8000`);
- `CXPILOT_WORKSPACE` (default `demo`);
- `CXPILOT_API_KEY`.

---

## 13. Tests (`backend/tests/`, 150 tests)

| File | Covers |
|---|---|
| `test_amazon_reviews_2023.py` | Sample builder: selection, sampling, mapping, quality flags |
| `test_text_and_language.py` | Cleaning; language rules, short text included |
| `test_chunking.py` | Passage splitting and offsets |
| `test_review_store.py` | Loads, idempotency, workspace isolation, hybrid search |
| `test_investigation_graph.py` | Graph paths, verifier (citations and numbers), baseline window, unrated reviews, interrupt/resume, decisions cut short or made twice, isolation, retries |
| `test_actions.py` | Action state machine and audit |
| `test_topics_alerts.py` (17) | Tagger mechanics (including `EncoderScorer` with a fake encoder), trends, Fisher, BH, rules, episodes |
| `test_topic_model_regression.py` | The **real published encoder** on the mock ground truth: praise untagged, every planted complaint tagged, praise next to a complaint adds nothing, revision pinned |
| `test_launch_pulse.py` | Peers, states, verdicts |
| `test_api.py` | Endpoints, auth, 409s, 503 when the LLM is disabled |
| `test_judgeme.py` | Judge.me paging, retries, privacy, rejected and unpublished reviews, the sync endpoint |
| `test_automations.py` | Overdue report, escalation levels, cooldown |
| `test_running_app.py` | The real API as a server with a stand-in AI: key, import, brands kept apart, approval; all 7 web pages open |

The database tests use a throwaway `cxpilot_test` database.

---

## 14. Automations (`automations/`, [docs/automations.md](docs/automations.md))

All three workflows call the public API with `X-API-Key`. The business rules live in the API, where they are tested.

### n8n: overdue-action escalation (`overdue_action_escalation.json`)
- **Runs:** weekdays at 08:17.
- **Flow:** `GET /actions/overdue-report` → build messages → notify webhook → `POST /actions/{id}/events`.
- **Overdue:** the action is approved, assigned, in progress or reopened, and its due date has passed.
- **Level:** `reminder` until 7 days overdue, `escalation` after that.
- **Cooldown:** the same level is not re-sent within 20 hours.
- **Audit:** every message sent is logged in the action's audit trail.

### n8n: weekly alert digest (`weekly_alerts_digest.json`)
- **Runs:** Mondays at 07:43.
- **Flow:** new open alerts from the last 7 days → one message.
- Nothing is sent when there are no new alerts.

**Verified:** both n8n workflows ran end to end with n8n 2.48.4 against the live API.
- First run: an escalation and a reminder were sent and logged.
- Second run: nothing was sent, because the cooldown held.

### Make: Google Drive CSV → import → Sheets log (`drive_csv_import.blueprint.json`)
- Each CSV dropped in a watched Drive folder is posted to `/imports/csv`.
- One row per file is added to an `Imports` sheet with: time, file name, HTTP status, batch id, inserted / skipped / rejected counts, non-English count and topic mentions.
- **Never imported into Make:** the blueprint format is unpublished and no Make account was available.

---

## 15. Deployment

### 15.1 Free public demo (live)
- **Host:** Streamlit Community Cloud, https://cxpilot.streamlit.app/
- **App settings:** repo `amisha-0709/CXPilot`, branch `main`, main file `deploy/streamlit_cloud/streamlit_app.py`, Python 3.12.
- **Boot on the first visit after a restart** (about 3–5 minutes):
  1. Download `pgdata.tar.gz` (about 2 GB) from the public HF dataset `ammu0709/cxpilot-demo-db` and extract it to `/tmp/cxpilot/pgdata`.
  2. Start `pgserver` (Postgres 16.2 + pgvector, local socket only).
  3. Run `alembic upgrade head`.
  4. Start FastAPI on 127.0.0.1:8000 in a background thread. It is not public.
  5. Render `frontend/streamlit_app.py`.
- **Memory:** about 1.7 GB, against the free tier's ~2.7 GB.
- **Behaviour:**
  - No login.
  - Visitors' changes reset on restart.
  - The app sleeps after several days without visitors.
  - No API is exposed.
  - Without an LLM key in the app's Secrets, `LLM_ENABLED=false`, so the Investigate buttons are disabled and there is no cost.
- **Turning AI on:** add `CXPILOT_ANTHROPIC_API_KEY` (or `LLM_API_KEY`) in the app's Secrets, then reboot.
- **Updating code:** merge to `main`; the app redeploys on its own.
- **Updating data:**
  1. `bash scripts/export_demo_db.sh`.
  2. `HF_TOKEN=… python scripts/publish_cloud_snapshot.py`. Run it as a **non-root** user, because `pgserver` refuses root. It uses `pgserver`'s own Postgres build and sets `dynamic_shared_memory_type=mmap` for a small `/dev/shm`.
  3. Reboot the app.
- **Current snapshot:** uploaded on 4 Dec 2026 (HF commit `8da26ab`). It contains the fine-tuned-encoder tags, 84 + 3 alerts and the rebuilt Launch Pulse reports. **The app must be rebooted once after PR #12** to load it.
- **Why not Hugging Face Spaces:** Docker Spaces now need a paid PRO plan (the API returned 402), so Hugging Face is used only for file hosting.

### 15.2 Docker alternative
The `Dockerfile` builds Ubuntu 24.04 + Postgres 16 + pgvector with the snapshot baked in. It runs on port 7860 and starts in about 6 s.

### 15.3 Local development
```bash
docker compose up -d                            # Postgres + pgvector on port 5433
pip install -r requirements.txt
alembic upgrade head
python scripts/load_synthetic.py                # invented sample data, about a minute
pytest                                          # set TEST_DATABASE_URL first, see README.md
# optional, the larger Amazon research sample:
python scripts/build_amazon_sample.py --max-lines 200000
python scripts/load_sample.py
python scripts/topics.py tag
uvicorn backend.api.main:app --port 8000
streamlit run frontend/streamlit_app.py
```

**Environment variables:**

| Variable | Default and meaning |
|---|---|
| `DATABASE_URL` | `postgresql+psycopg:///cxpilot?host=/var/run/postgresql` |
| `CXPILOT_API_KEY` | API shared secret (unset means no auth) |
| `CXPILOT_ANTHROPIC_API_KEY` / `ANTHROPIC_API_KEY` | Claude API key |
| `ANTHROPIC_MODEL` | Default `claude-haiku-5-5` |
| `LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` | OpenAI-compatible provider settings |
| `LLM_ENABLED` | `false` disables new investigations |
| `CXPILOT_API_URL`, `CXPILOT_WORKSPACE` | UI settings |
| `HF_TOKEN` | Only for publishing the encoder or snapshot |

**Settings:** copy `.env.example` to `.env`. `compose.yaml` starts the local database.

---

## 16. Command cheat sheet

```bash
# topics
python scripts/topics.py [--workspace mock] tag
python scripts/topics.py summary --category home_appliances --from 2022-01-01
python scripts/topics.py trend stopped_working --product amz23-p-B07NVJP82G --from 2021-01-01

# alerts
python scripts/alerts.py run --as-of 2022-01-01
python scripts/alerts.py scan --from 2021-01-01 --to 2023-09-01
python scripts/alerts.py --workspace mock scan --from 2024-10-01 --to 2025-09-01
python scripts/alerts.py list --status open
python scripts/alerts.py show ALR-202110-d4a537f9
python scripts/alerts.py investigate ALR-202201-a8c474ad
python scripts/alerts.py dismiss ALR-...

# Launch Pulse
python scripts/launch_pulse.py candidates --category headphones
python scripts/launch_pulse.py report amz23-p-B0BMXP1S36 [--as-of 2020-06-21]
python scripts/launch_pulse.py --workspace mock report mock-p-nimbus-x2
python scripts/launch_pulse.py investigate LP-16d199f3b0 comfort_fit

# investigations
python scripts/investigate.py "What are customers complaining about with countertop ice makers?"
python scripts/investigate.py --resume INV-xxxx --approve --reviewer you@company.com --notes "Assign to QA"
python scripts/investigate.py --show INV-xxxx

# tagger
python scripts/label_topics.py [--sentences]                 # silver labels (needs a Claude key)
python scripts/train_topic_encoder.py                         # evaluate only (~15 min)
HF_TOKEN=... python scripts/train_topic_encoder.py --final --push ammu0709/cxpilot-topic-tagger

# deployment data
bash scripts/export_demo_db.sh
HF_TOKEN=... python scripts/publish_cloud_snapshot.py
```

---

## 17. Project history (pull requests on `amisha-0709/CXPilot`)

| PR | Branch | What it added |
|---|---|---|
| #1 | data/amazon-2023-sample | Unified schema, Amazon 2023 sample builder, cleaning, language ID |
| #2 | db/postgres-pgvector | Postgres + pgvector storage, passages, hybrid search, rerank |
| #3 | agent/langgraph-investigation | LangGraph investigation, verifier, approval interrupt, actions |
| #4 | agent/investigation-followups | Claude API provider, retries, evidence diversity, fixes |
| #5 | agent/topics-trends-alerts | 20-topic taxonomy, first tagger, trends, Fisher + BH alerts |
| #6 | agent/launch-pulse | Launch Pulse with age-matched peers |
| #7 | agent/web-app | FastAPI + Streamlit app, CSV import |
| #8 | agent/automations | n8n and Make workflows, escalation rules, mock connector |
| #9 | agent/tagger-accuracy | Sentence-level tagger + complaint gate (F1 0.58), alert episodes, signal stats in investigations |
| #10 | agent/deployment | Free Streamlit Cloud deployment, `pgserver` snapshot, `LLM_ENABLED`, Dockerfile |
| #11 | agent/live-link | Live demo link |
| #12 | agent/topic-encoder | Fine-tuned bge-small topic encoder (F1 0.67); retag, alert and Launch Pulse replay; docs |
| #13 | claude/gracious-pasteur-nl4kk6 | This file |
| #14 | claude/investigation-baseline | Baseline window in alert investigations; fixes for unrated reviews and OpenRouter failures |

**Working conventions:**
- One branch and one PR per feature.
- The repository owner reviews and merges.
- No credentials in git; review text never committed.

---

## 18. Known limits and open work

**Validation and data:**
- **No user interviews.** The commercial premise is unvalidated. Next step: 5–8 conversations with electronics product managers, CX leads or Amazon brand owners.
- **Licence.** The Amazon 2023 data is research or demo only. Commercial use needs customer exports or authorised connectors.
- **Historical data.** The demo data ends in Sep 2023, so monitoring is a replay. Per-product volumes are small.

**Accuracy:**
- **Silver labels.** Tagger accuracy is measured against Claude labels (ceiling 0.82). A human-labelled check set (400–600 reviews) is the most important next step.
- **Weakest topics.** More labelled sentences for core function, not as described, setup and software are the most likely next F1 gain.
- **Retrieval benchmark.** Search quality was judged by inspection only.

**Statistics and investigations:**
- **Alert FDR.** It is controlled within each monthly run, not across a scan.
- **Number checks.** The verifier checks that a number exists in the inputs, not that a sentence assigns it to the right window or direction. Evidence comes only from the scope window, not the baseline.

**Product:**
- **Connectors.** Judge.me has not been run on a real store. It gives every product in an import the same category, and edits made in Judge.me after an import are not picked up. Trustpilot needs a business account. Amazon SP-API gives only aggregate topics and needs a brand partner.
- **Make.** The blueprint has not been imported or tested.
- **Public demo.** No login, changes reset on restart, the API is not exposed (so automations run only against a local deployment), and AI is off unless a key is added.
- **Out of MVP scope:** scraping, languages other than English, microservices, auto-replies to customers.

---

## 19. Documentation index
- [docs/research/research_report.md](docs/research/research_report.md): competitors, data rights, API feasibility, methods, risks, MVP spec
- [docs/data_sources.md](docs/data_sources.md): demo data, build, schema mapping, limits
- [docs/retrieval.md](docs/retrieval.md): storage, search pipeline, measurements
- [docs/investigation_workflow.md](docs/investigation_workflow.md): graph, guarantees, action lifecycle, providers
- [docs/topics_and_alerts.md](docs/topics_and_alerts.md): taxonomy, tagger training and accuracy, trends, alert rules and results
- [docs/launch_pulse.md](docs/launch_pulse.md): baseline method, states, tests, demo results
- [docs/web_app.md](docs/web_app.md): running, pages, endpoints, CSV format
- [docs/automations.md](docs/automations.md): n8n, Make, mock connector, ground-truth results
- [docs/deployment.md](docs/deployment.md): Streamlit Cloud, snapshot updates, Docker
- [docs/STATUS.md](docs/STATUS.md): what works, what breaks, what is only a demo
- [docs/PROBLEM.md](docs/PROBLEM.md): the problem statement
- [docs/architecture.svg](docs/architecture.svg): the system on one page
