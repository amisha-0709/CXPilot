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

**Tagger** (`backend/intelligence/topic_tagger.py`, version `sentence-gate0.5-cal-C1.0-n12302`):
1. Each passage is split into sentences (`backend/intelligence/sentences.py`).
2. Every sentence is embedded with MiniLM. Single-sentence passages, which include most titles, reuse their stored passage embedding.
3. Two kinds of logistic-regression heads score each sentence:
   - **a complaint gate:** "does this sentence report any problem?". Sentences it scores below 0.5 get no topic.
   - **one head per topic**, each with its own threshold.
4. A passage gets a topic when any of its sentences does.

Scoring sentences keeps praise in one sentence ("Easy to pair with my phone") from turning the passage it sits in into a complaint. The gate stops praise that is about a topic ("Battery easily lasts my whole workday") from being tagged as that topic.

The topic thresholds are **count-calibrated**: in cross-validation, each topic tags as many passages as the labels contain. Topic rates are therefore not inflated by thresholds tuned for recall. This also scored slightly better F1 than F1-optimal thresholds (0.578 vs 0.569), because those over-predicted weak topics by up to 1.7×.

The weights, thresholds and metrics are in `backend/intelligence/topic_model.json`.

**How it was trained and measured.**
1. Claude (`claude-haiku-5-5`) labelled 5,972 random passages, 60% from 1–3★ reviews and 40% from 4–5★ (`scripts/label_topics.py`). It then labelled them again **sentence by sentence**: 12,302 sentences (`--sentences`).
2. The passages were split by review into 3,576 for training and 2,395 held out. Thresholds come from 5-fold cross-validation on the training part, grouped by review.
3. The numbers below are on the held-out part, against passage labels derived from the sentence labels (`scripts/evaluate_topics.py --sentence-labels …`).
4. The same script also checks each tagger against the mock connector's planted ground truth (see [automations.md](automations.md#mock-connector-labelled)).

| Tagger | Micro F1 | Macro F1 | "Any complaint?" F1 | Mock: praise-only reviews tagged |
|---|---|---|---|---|
| Seed-phrase similarity (no training) | 0.38 | 0.38 | 0.67 | not measured |
| Logistic regression on passage embeddings (previous) | 0.52 | 0.51 | 0.80 (P 0.77) | **84%** |
| Sentence heads, no gate | 0.58 | 0.57 | 0.82 | 61% |
| **Sentence heads + complaint gate (used)** | **0.58** | **0.57** | **0.82** (P 0.87, R 0.78) | **0%** |

The seed-phrase row was measured against the earlier passage labels. The other rows use the same held-out passages.

On real reviews the gate adds little F1; its value is precision on positive text:
- On the mock set, praise-only reviews tagged fall from 61% to 0%.
- On held-out 4–5★ passages, the tagger flags 24.0%, against 18.7% that really contain a complaint. Gate cut-offs of 0.3 and 0.4 flagged 29.4% and 27.5%.

On the mock set, the used tagger finds every planted complaint (recall 1.00 for all five planted topics). Charging, connectivity, battery and comfort have no false positives. The remaining extra tags are defensible:
- "The audio cuts out because the connection is unstable" is also tagged as sound quality;
- "will not charge anymore" is also tagged as stopped working.

Per topic, held-out F1 ranges from 0.68–0.73 (stopped working, support and warranty, charging, accuracy) down to 0.42–0.44 (core function, build quality, not as described).

The gate cut-off (0.5) and the calibration were chosen by comparing variants on these held-out passages and the mock set:
- a softer, multiplicative gate lowered F1 to 0.51;
- cut-offs from 0.3 to 0.5 all scored micro F1 0.578–0.580, so the choice rested on the mock and 4–5★ checks above.

Because choices were made while looking at the held-out passages, treat the reported F1 as slightly optimistic.

**Limits:**
- The labels are *silver*: they come from an LLM, not from people. A human-labelled check is still the best next step.
- Absolute rates are approximate. Treat topic shares as relative signals, comparable over time and across products tagged by the same tagger version.
- Retagging the whole workspace now embeds sentences. For the 325,581 demo passages that takes about 16 minutes on 4 CPU cores, instead of 45 seconds. New imports are tagged as they are loaded.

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
| Repeats | an issue that was last significant (when alerted or later as continuing) in the previous 3 months is *continuing*: no new alert, and the alert's `last_significant_as_of` moves forward | one alert per episode, however long it lasts |

Each alert stores every input of the test, including counts, rates, p, q and the number of tests, plus the tagger version and up to 8 evidence reviews. That makes it possible to check any alert by hand.

**Replay on the demo workspace** (`scan --from 2021-01-01 --to 2023-09-01`, 33 monthly runs) produces **91 new alerts**, about 2–3 a month. 34 of them stayed significant in later runs and were reported as *continuing* instead of being alerted again. Example:

> **ALR-202201-a8c474ad**, stopped working, AGLUCKY countertop ice maker: 34.8% (40/115) of reviews in Oct–Dec 2021 vs 17.2% (81/470) in the baseline year · ×2.0 · p = 5.5e-05, q = 0.014 over 1,140 tests.

This is the same early-failure pattern that the earlier manual investigation found.

The first tagger produced 79 alerts. The sentence-level tagger finds more, most likely because praise no longer inflates the baselines; there is no ground truth for the demo data to confirm this. Spot-checks of new alerts showed on-topic complaints as evidence, for example tablets "stopped working after a week" and support "won't let me get another". A borderline case is a power bank's "won't charge my phone" tagged as connectivity (q = 0.049).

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

The alert's counts, shares, ratio and q-value are passed to the analyst as `STATS.signal`. It may quote them, since the number verifier accepts them, and it says whether the retrieved reviews are consistent with them.

The run pauses for human approval as usual, and the alert records the investigation id.

**Known gap:** the investigation does not yet receive the alert's baseline numbers, so its analysis cannot speak to the increase itself. Passing the alert statistics into the verified STATS block is planned.
