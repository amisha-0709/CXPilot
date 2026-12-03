# Complaint topics, trends and emerging-issue alerts

```
review passages (already embedded) ─► topic tagger ─► topic_mentions
                                                         │
                     monthly trends ◄────────────────────┤
                                                         ▼
                        alerts run (as of a month) ─► alerts ─► investigate ─► LangGraph investigation ─► approval ─► action
```

## 1. Topics
`backend/intelligence/aspects.py` defines 20 **complaint** topics:
- stopped working
- dead on arrival
- battery
- charging
- connectivity
- noise
- sound quality
- display
- performance
- software
- comfort and fit
- build quality
- leaks
- overheating
- core function
- accuracy
- support and warranty
- setup
- not as described
- value

A passage is tagged only when it *reports a problem* with that aspect. "Battery lasts all day" is not a battery complaint. One passage can have several topics.

**Tagger.** There is one logistic-regression head per topic over the MiniLM passage embeddings that are already stored, so tagging needs no new model calls. All 325,581 English passages of the demo workspace take about 45 seconds on CPU. The weights and per-topic thresholds are in `backend/intelligence/topic_model.json`.

**How it was trained and measured.**
1. Claude (`claude-haiku-5-5`) labelled 5,972 random passages: 60% from 1–3★ reviews and 40% from 4–5★ (`scripts/label_topics.py`).
2. The passages were split by review into 3,577 for training and 2,395 held out. Thresholds come from 5-fold cross-validation on the training part.
3. The numbers below are on the held-out part (`scripts/evaluate_topics.py`).

| Tagger | Micro F1 | Macro F1 | "Is this passage a complaint?" F1 |
|---|---|---|---|
| Seed-phrase similarity (no training) | 0.38 | 0.38 | 0.67 |
| **Logistic regression on embeddings (used)** | **0.54** | **0.53** | **0.79** (P 0.75, R 0.85) |

Per topic, F1 ranges from 0.69–0.70 (stopped working, accuracy, charging) down to 0.33–0.40 (setup, core function, build quality).

**Limits:**
- The labels are *silver*: they come from an LLM, not from people.
- The tagger is tuned for recall, so absolute rates overstate some topics. For example, "core function" is tagged in about half of the appliance reviews.
- Treat topic shares as relative signals, comparable over time and across products tagged by the same tagger version. Do not read them as exact prevalence.
- Improving the tagger is planned once the remaining features are built. Options include human-labelled checks, more labels for weak topics, and a fine-tuned classifier.

The labelled passages contain review text, so they stay in local, git-ignored files and are not committed.

## 2. Trends
`backend/services/topics.py` provides two views:
- `topic_summary`: topic shares for a scope.
- `monthly_trend`: per month, the reviews mentioning the topic out of all English reviews in scope.

Rates are per review: a review counts once, however many of its passages mention the topic. Months with no reviews are shown as gaps. In the CLI, months with fewer than 30 reviews are marked unreliable.

```bash
python scripts/topics.py tag
python scripts/topics.py summary --category home_appliances --from 2022-01-01
python scripts/topics.py trend stopped_working --product amz23-p-B07NVJP82G --from 2021-01-01
```

## 3. Emerging-issue alerts
`backend/services/alerts.py`. A run *as of* a month compares, for every product and every category and every topic:

| Window | Period |
|---|---|
| recent | the 3 months before `as_of` |
| baseline | the 12 months before that |

| Rule | Default | Why |
|---|---|---|
| Test | one-sided Fisher exact test on mentions vs non-mentions, recent vs baseline | exact for small counts; only rises alert |
| Multiple testing | Benjamini–Hochberg, q ≤ 0.05, across every pair tested in the run | about 1,000 pairs per run |
| Minimum data | ≥ 60 recent and ≥ 120 baseline reviews in the scope | otherwise the pair is counted as *insufficient data*, never as "no issue" |
| Minimum effect | ≥ 8 recent mentions and a rate ratio ≥ 1.5 (with +0.5 smoothing) | ignore tiny or trivial rises |
| Repeats | an issue already alerted in the previous 3 months is *continuing*, not a new alert | one alert per episode |

Each alert stores every input of the test, including counts, rates, p, q and the number of tests, plus the tagger version and up to 8 evidence reviews. That makes it possible to check any alert by hand.

**Replay on the demo workspace** (`scan --from 2021-01-01 --to 2023-09-01`, 33 monthly runs) produced **79 new alerts**, about 2–3 a month. Example:

> **ALR-202201-a8c474ad**, stopped working, AGLUCKY countertop ice maker: 34.8% (40/115) of reviews in Oct–Dec 2021 vs 17.2% (81/470) in the baseline year · ×2.0 · p = 5.5e-05, q = 0.014 over 1,140 tests.

This is the same early-failure pattern that the earlier manual investigation found.

The demo data is historical and ends in September 2023, so every run takes an explicit `--as-of` (replay mode). FDR is controlled within each run, not across the 33 runs of a scan.

```bash
python scripts/alerts.py run --as-of 2022-01-01
python scripts/alerts.py scan --from 2021-01-01 --to 2023-09-01
python scripts/alerts.py list --status open
python scripts/alerts.py show ALR-202201-a8c474ad
python scripts/alerts.py investigate ALR-202201-a8c474ad   # status → investigating
python scripts/alerts.py dismiss ALR-...
```

`investigate` starts the LangGraph investigation (see [investigation_workflow.md](investigation_workflow.md)) with a fixed scope:
- the alert's product or category
- the recent window

The run pauses for human approval as usual, and the alert records the investigation id.

**Known gap:** the investigation does not yet receive the alert's baseline numbers, so its analysis cannot speak to the increase itself. Passing the alert statistics into the verified STATS block is planned.
