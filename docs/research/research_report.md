# CXPilot — pre-build research report (v0.1, 2026-12-03)

Scope: the eight deliverables in §5 of the brief. Labels used throughout:
**[Verified]** checked against a primary source or measured here; **[Vendor claim]** from the vendor's own marketing; **[3rd-party]** review sites, analyst snippets or blogs; **[Hypothesis]** needs validation.

> Headline: the data and analytics are feasible for an individual build. The commercial premise is the weak point. Every capability in the brief already exists in at least one product. Two things are the realistic differentiators to test with users: (a) **closed-loop launch/version monitoring with traceable evidence**, priced for small electronics brands, and (b) **open, inspectable methodology**. No user evidence has been collected yet; see §2.

---

## 1. Competitor analysis

| Product | Review/product focus | Notable capabilities | Price signal | Evidence |
|---|---|---|---|---|
| **Wonderflow** | **Consumer electronics and appliances; closest competitor** | Aspect sentiment on reviews (a 5★ review with a broken part counts as negative for that topic); competitor SKU benchmarking; "marketplace" of millions of indexed CE products from 1000+ retailers with daily refresh; YouTube/Reddit monitoring; launch-reaction tracking | ~$30k/yr estimate | [Vendor claim] [wonderflow.ai/industry/consumer-electronics](https://www.wonderflow.ai/industry/consumer-electronics), [customer-review-analysis](https://www.wonderflow.ai/customer-review-analysis); price [3rd-party, competitor-written] [enterpret.com guide](https://www.enterpret.com/guides/the-6-best-wonderflow-alternatives-in-2026) |
| **unitQ** | Product quality from all feedback channels | Quality-issue and bug detection in any language and channel; real-time alerts; flags anomalies after releases | Quote only | [3rd-party] [Capterra](https://www.capterra.com/p/201856/unitQ-Monitor/), [AWS Marketplace](https://aws.amazon.com/marketplace/pp/prodview-okcaeu6c542ko) |
| **Enterpret** | General product feedback (SaaS-leaning) | Unified feedback, adaptive taxonomy | Custom, by volume and integrations | [3rd-party] [G2](https://www.g2.com/compare/chattermill-vs-enterpret-inc-enterpret), [Chattermill comparison (competitor)](https://chattermill.com/compare/chattermill-vs-enterpret-comparison) |
| **Chattermill** | CX analytics (retail, finance, travel) | Cross-channel themes and sentiment | Median ~$30k/yr (range $6.9k–$140k), Vendr via the vendor's own blog | [3rd-party] [chattermill.com/blog/thematic-alternatives](https://chattermill.com/blog/thematic-alternatives) |
| **Thematic** | Feedback/survey text analytics | Editable, human-curated theme taxonomy | G2 lists $25k/yr entry (sources conflict) | [3rd-party] [G2](https://www.g2.com/compare/enterpret-inc-enterpret-vs-thematic) |
| **Unwrap** | Feedback intelligence → action | Alerts on sentiment shifts; Jira integration (one reviewer calls it clunky) | Not public | [3rd-party] [G2](https://www.g2.com/products/unwrap-ai/pricing) |
| **Shulex VOC / VOC.AI** | **Amazon review analysis for sellers** | Review reports, competitor ASIN analysis | **$79–99/mo Pro; $299 Team** | [Vendor] [shulex.com/price](https://www.shulex.com/price) |
| **Revuze** | GenAI consumer insights from reviews | API available | Not public | [3rd-party] [Capterra UK](https://www.capterra.co.uk/software/179229/revuze) |
| AppFollow, Qualtrics, Medallia, Kapiche | App reviews / enterprise XM / text analytics | Not researched in depth in this pass | — | Gap; to do |

Also found but not in the brief: **Shulex VOC**, **Revuze**, **Yogi** (cited as doing topic sentiment and benchmarking for consumer goods in a competitor guide; unverified). n8n even publishes a free template: *Apify → Gemini → Google Sheets Amazon review analysis* ([n8n.io/workflows/11027](https://n8n.io/workflows/11027-extract-and-analyze-amazon-reviews-with-apify-gemini-ai-and-save-to-google-sheets/)). That is the real "do-it-yourself" baseline CXPilot competes with.

**Commoditised:** sentiment, aspect sentiment, theme clustering, trend charts, alerts, competitor benchmarking (Wonderflow), Amazon-review reports (Shulex, cheap).
**Underserved / less visible (hypotheses):**
1. A **launch and version window as a first-class object**: baseline vs post-launch with explicit sample-size rules and "no baseline" states. Wonderflow and unitQ mention launches and releases; how rigorous they are is unknown. *[Hypothesis]*
2. **Closed loop**: issue → approved action → owner → *later* feedback measured against the action date. Unwrap/Medallia do routing; measuring before/after on review data is rarely shown publicly. *[Hypothesis]*
3. **Price gap**: about $100/mo seller tools that are Amazon-only versus $25–30k/yr enterprise platforms. A mid-tier for small electronics brands using CSV exports is plausible. *[Hypothesis; needs willingness-to-pay evidence]*

**Narrowest defensible differentiator (proposal):** *"Product Launch Pulse with evidence-traceable alerts and a closed action loop, for small and mid electronics brands, from CSV or exports."* Combining features alone is not unique; defensibility would come from (i) an electronics-specific aspect taxonomy and evaluation set, (ii) statistically honest alerts, and (iii) workflow fit. All three must be shown with users.

**Needs enterprise access or expensive data:** cross-retailer scraping at Wonderflow scale (legal and cost); Bazaarvoice and Trustpilot data; Amazon SP-API (seller/vendor only).

## 2. User / problem validation

**Status: NOT validated.** No interviews were run; none are invented here.
Indirect evidence only:
- Manual practice is spreadsheet tagging of 1–2★ reviews; automated scraping of Amazon breaks Amazon's terms ([Seller Labs](https://www.sellerlabs.com/knowledge-base/ai-powered-review-analysis-turn-1-000-reviews-into-an-action-list/), [Gorilla ROI](https://www.gorillaroi.com/blog/export-amazon-reviews)) [3rd-party].
- One vendor-written source reports a team spending "hundreds of hours" tagging manually ([Unwrap blog](https://unwrap.ai/blog-post/four-reasons-why-excel-isnt-your-best-friend-when-analyzing-customer-feedback)) [Vendor claim].
- Searches did not surface relevant Reddit threads; that needs a direct search of r/ProductManagement, r/AmazonSeller and r/FulfillmentByAmazon.

**Next step (user):** 5–8 conversations with CE product managers, CX leads or Amazon brand owners, using the 10 questions in §5A of the brief. Add three more: *what review exports do you already have; would you upload them to a third party; what would you pay.*

## 3. Dataset comparison and data rights

| Dataset | Rights | Commercial? | Fit |
|---|---|---|---|
| **Amazon Reviews 2023** (McAuley Lab) | **No licence.** The author states on HF: *"we are not in a position to assign a license to this dataset or dictate the terms of its usage… made available primarily for research purposes"* [Verified: [HF discussion #1](https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023/discussions/1)]. The HF card has no license field [Verified via API]. | **No**: treat as research/demo only; do not redistribute | Best domain fit |
| **Annotated UX corpus** (Zenodo 22370774, Sep 2026) | Annotations are original work, but **no licence field** on the record. Text comes from a Kaggle set "MIT License… not intended for commercial use" [Verified: Zenodo API] | Text: no. Annotations: unclear | 10,011 app reviews, 7 UX aspects, pos/neg/mixed, κ-equivalent α=0.84. **Wrong domain** (apps), useful only for method checks |
| **GenAI app reviews** (Mendeley dnkdxxdpzk) | Licence not confirmed (page not reachable from here); scraped Google Play text | Unclear | Off-domain; **recommend dropping** |
| Amazon Review Data 2018 | Same research-only posture | No | Superseded by 2023 |
| **User CSV / authorised exports** | Customer owns or licenses | Yes | **The only clean commercial path** |
| **Synthetic electronics reviews** (to generate) | Ours | Yes | Public demo, edge-case tests |

### Measured profile: Amazon 2023 *Appliances*, first 200,000 rows [Verified, measured here]
- File sizes: Appliances 0.93 GB, Cell Phones 9.34 GB, **Electronics 22.6 GB** (metadata: 0.29 / 4.0 / 5.25 GB). Stream and sample; never commit.
- 33,283 parent products. Dates run 2003 to **Mar 2023**, so the data is **historical**: no "live" trends, and launch demos must replay history.
- Ratings are **72.4% 5★**, with 8.0% 1★ and 3.3% 2★. Complaint signal is sparse, so alert thresholds must account for this.
- Verified purchase 95.6%; helpful votes > 0 in 20.6%; images 3.5%; empty text 0.03%.
- **11.8% have ≤3 words** ("good", "OK"). Exact duplicate texts (>20 chars) 1.4%; true duplicates (same user, product and text) 0.3%.
- **Language:** Lingua tagged 96.5% English in a 3k sample. Hand inspection showed most "non-English" hits were **short English misclassified** ("Perfect fit"→Latin, "good"→Somali, "Love it"→Slovene); real non-English (mostly Spanish) is about 1%. Also `[[VIDEOID:…]]` placeholder tokens. Implication: language ID needs a minimum length plus a confidence threshold plus an "undetermined" class.
- **Trend sufficiency:** only **50 products ever reach ≥30 reviews in a quarter** (220 product-quarters). Product-level emerging-issue detection is feasible only for a small head of popular products; the top 50 products hold 12.4% of reviews. Use monthly or quarterly windows and category- or brand-level aggregation for the tail.
- Product↔review join: `parent_asin` links to `meta_*.jsonl` (per the docs; join not yet tested). Metadata has no explicit product version, so "version" must come from title, model parsing or user-supplied mapping.

## 4. API integration feasibility

| Source | What you actually get | Access | Feasibility for this project |
|---|---|---|---|
| **Amazon SP-API Customer Feedback** | **Not raw reviews.** Top 10 positive and negative *review topics* per child ASIN or browse node, with mention counts and star-rating impact, plus 6-month trends. Weekly refresh; English only; US/UK/FR/IT/DE/ES/JP | Brand Analytics (vendor) or Selling Partner Insights (seller) role, **plus authorisation from a selling partner** | Low without a brand partner. Useful later as an *aggregate signal source* ([docs](https://developer-docs.amazon.com/sp-api/docs/customer-feedback-api)) [Verified docs via search] |
| **Bazaarvoice Conversations** | Product reviews, Q&A, stats per client instance | Client API enabled, key approved by the client's tech admin; **Enterprise package**; strict content-integrity terms (no editing) | Only through a Bazaarvoice client ([terms](https://www.bazaarvoice.com/legal/terms-of-use/conversations-api/)) [3rd-party summary of docs] |
| **Trustpilot** | Business-unit reviews; **product reviews exist** (public endpoint with API key; private summaries with business OAuth) | API module on a paid business plan; partner credentials; summary limits (about 1,000) | Medium. The most realistic *real* connector if a test business account can be obtained ([product reviews API](https://developers.trustpilot.com/product-reviews-api/)) |
| **Google Business Profile** | Location reviews (v4 `accounts.locations.reviews.list`, 50/page) | Access request up to 14 days; must manage the profile; reports of the reviews endpoint staying at quota 0 after approval | Low relevance (location, not product) ([FAQ](https://developers.google.com/my-business/content/faq)) |
| Best Buy API | Catalogue and specs only | Key | Enrichment only; **not** a review source (per the brief) |

**Recommendation:** ship **CSV/export ingestion plus a connector interface** with one clearly labelled **mock connector**. Attempt Trustpilot as the first live connector only if a business account is available. Keep the SP-API topics adapter as a later "signal" connector.

## 5. ML / LLM method comparison (initial; to be measured on our benchmark)

| Task | Default (deterministic/ML) | When to use an LLM | Evidence |
|---|---|---|---|
| Language ID | **Lingua** with min-length and confidence → `und` | Never | Measured short-text failure mode above; Lingua slower than fastText by about 50× in its own README benchmarks ([PyPI](https://pypi.org/project/lingua-language-detector/)) |
| Overall sentiment | Rating-aware baseline + fine-tuned transformer (e.g. DeBERTa/RoBERTa sentiment) | Mixed/sarcasm adjudication on a sample | DeBERTa consistently strong ([IEEE Access 2024](https://doaj.org/article/00b2b82b6517496e897ce8a060386c57)) |
| Aspect extraction + polarity | Taxonomy seed + embedding-similarity tagging; compare with PyABSA/DeBERTa ABSA | **LLM structured extraction** as a candidate, cached and evaluated | Fine-tuned models beat zero/few-shot LLMs on SemEval ([arXiv 2508.08649](https://arxiv.org/abs/2508.08649v1)); top SemEval *laptop* ABSA about 82–88% accuracy ([arXiv 2407.02834](https://arxiv.org/html/2407.02834v3)) |
| Theme clustering | sentence-transformers (MiniLM, verified working here) + HDBSCAN/agglomerative; c-TF-IDF labels | LLM to *name* clusters from retrieved exemplars | — |
| Duplicates | Exact hash + MinHash/embedding cosine | No | 1.4% exact dup rate measured |
| Emerging issues | Two-proportion z-test or Poisson/binomial vs baseline window, minimum n, Benjamini–Hochberg across aspects | LLM summarises *after* the stats fire | Required by brief §D5 |
| Investigation Q&A | pgvector retrieval + SQL aggregates | LLM composes the answer **only from retrieved rows and computed numbers**, with review IDs | — |

LLM provider: OpenRouter is wired and working. Gemini is blocked by the key's restriction (see 00_ENVIRONMENT.md). Uploaded customer text must not go to an external LLM without workspace opt-in (brief §7).

## 6. Feature prioritisation (proposed MVP order)

1. **Must:** CSV import with mapping, validation, dedupe and language ID; unified schema with provenance; sampled Amazon demo set (research-labelled) and synthetic set.
2. **Must:** aspect sentiment, themes, and trends with sample sizes shown; emerging-issue alerts with stated test, baseline and n.
3. **Must (signature):** Launch Pulse with baseline/no-baseline states, launch report.
4. **Must:** evidence-backed investigation (retrieval + LangGraph with a human approval interrupt) → action tracker with audit log and reopen.
5. **Should:** one n8n workflow (overdue-action escalation), one Make workflow (Drive → ingest API → Sheets), mock connector.
6. **Could:** Trustpilot live connector; competitor comparison; SP-API topics adapter.
7. **Won't (MVP):** scraping, multi-language, microservices, auto-replies to customers.

## 7. Risk and limitation register

| # | Risk | Severity | Mitigation |
|---|---|---|---|
| R1 | Amazon 2023 has no licence | High | Demo and research only, labelled in UI and README; no redistribution; synthetic set for the public demo |
| R2 | No user validation yet | High | Interviews before Launch Pulse UX is locked |
| R3 | Data ends Mar 2023; sparse per-product volume (50 products ≥30/qtr) | High for alerts | Replay mode; category/brand aggregation; minimum-n rules |
| R4 | No live product-review API reachable without partners | Medium | CSV-first; labelled mock; Trustpilot attempt |
| R5 | Positivity skew (72% 5★) | Medium | Aspect-level negatives inside positive reviews; rate-based tests |
| R6 | Short-text language ID errors | Medium | Min length, confidence, `und` bucket (measured) |
| R7 | n8n Sustainable Use License: fine for internal use, grey for customer-facing SaaS | Medium | Self-host for internal automations only; confirm with license@n8n.io before commercial use ([n8n FAQ](https://docs.n8n.io/n8n-community-license/community-license/license-faq)) |
| R8 | Make free tier: 1,000 credits/mo, 2 scenarios; needs a public endpoint | Low | One scenario; deploy or tunnel for the demo ([Make credits](https://help.make.com/credits?pc=us)) |
| R9 | Prompt injection in review text | Medium | Treat review text as data; structured outputs; no tool calls driven by review text |
| R10 | Wonderflow overlap on the electronics niche | Medium | Compete on price, transparency and launch loop; verify Wonderflow's launch features in a demo |
| R11 | Repo write access | Resolved | Push access granted |

## 8. Proposed MVP specification (for review — not started)

- **Architecture:** modular monolith. FastAPI + Postgres 16/pgvector + SQLAlchemy/Alembic; Streamlit UI calling the API; LangGraph only for the investigate → recommend → **approve (interrupt)** → create-action graph with a Postgres checkpointer; n8n and Make call the public API only.
- **Data:** sample about 50k Amazon reviews across Appliances, Cell Phones and Electronics, focused on head products for trend demos; synthetic electronics set of about 2k with planted launch defects (a ground-truth alert scenario); 400–600 hand-labelled benchmark reviews (held out).
- **Definition of done:** the brief's §10, with each metric shown alongside n, date range and source.

### Decisions needed from you before building
1. Accept "Amazon 2023 = research/demo only, synthetic data for the public demo"?
2. Accept "CSV-first plus a labelled mock connector; Trustpilot only if you have a business account"?
3. Who can we interview (5–8 people), and is Launch Pulse the signature workflow to validate first?
4. ~~Repo access~~: resolved.
5. LLM provider: OpenRouter (working) or fix the Gemini key?

### Not yet done in this pass
AppFollow, Qualtrics, Medallia and Kapiche deep dives; hands-on competitor demos; Mendeley licence check (host not allowed); the meta-join test; Reddit and community evidence; any model benchmarking (needs the labelled set first).
