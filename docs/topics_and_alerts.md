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

**Tagger** (`backend/intelligence/topic_tagger.py`, version `encoder-bge-small-en-v1.5-e5-n12302`):
1. Each passage is split into sentences (`backend/intelligence/sentences.py`).
2. Every sentence goes through a **fine-tuned encoder**: `BAAI/bge-small-en-v1.5` (33M parameters), trained end to end on the labelled sentences, with one linear output per topic over its mean-pooled output.
3. Each topic has its own threshold. A passage gets a topic when any of its sentences reaches it.

Scoring sentences keeps praise in one sentence ("Easy to pair with my phone") from turning the passage it sits in into a complaint. Fine-tuning taught the encoder itself the difference between topic-shaped praise ("Battery easily lasts my whole workday") and a complaint. The earlier tagger needed a separate complaint gate for that; this one does not (with or without a gate it scores the same).

The encoder is published as the Hugging Face model repo [`ammu0709/cxpilot-topic-tagger`](https://huggingface.co/ammu0709/cxpilot-topic-tagger). `backend/intelligence/topic_model.json` pins it by revision and holds the head, thresholds and metrics, so a given tagger version always produces the same tags. Training and publishing: `scripts/train_topic_encoder.py` (about 45 minutes on 4 CPU cores).

The topic thresholds are **count-calibrated**: on labelled passages the model did not train on, each topic tags as many passages as the labels contain, so topic rates are not inflated.

**How it was trained and measured.**
1. Claude (`claude-haiku-5-5`) labelled 5,972 random passages, 60% from 1–3★ reviews and 40% from 4–5★ (`scripts/label_topics.py`). It then labelled them again **sentence by sentence**: 12,302 sentences (`--sentences`).
2. The passages were split by review: 40% held out (2,395 passages) for the numbers below. Of the rest, 80% of reviews trained the evaluated model and 20% set its thresholds.
3. The numbers are on the held-out part, against passage labels derived from the sentence labels. The mock connector's planted ground truth is checked too (see [automations.md](automations.md#mock-connector-labelled)).
4. The saved model is the same recipe trained on **all** labelled sentences. Its thresholds are set so that, on 20,000 unlabelled demo passages, each topic is tagged as often as by the evaluated model.

| Tagger | Micro F1 | Macro F1 | Held-out 4–5★ passages flagged (labelled: 18.7%) | Mock: praise-only tagged / unplanted topics per 100 |
|---|---|---|---|---|
| Seed-phrase similarity (no training) | 0.38 | 0.38 | not measured | not measured |
| Logistic regression on MiniLM passage embeddings | 0.52 | 0.51 | not measured | 84% / not measured |
| MiniLM sentence heads + complaint gate (previous) | 0.58 | 0.57 | 24.0% | 0% / 6.3 |
| **Fine-tuned bge-small sentence encoder (used)** | **0.67** (P 0.68, R 0.66) | **0.67** | **18.8%** | **0% / 0.0** |

The seed-phrase row was measured against the earlier passage labels. The other rows use the same held-out passages.

The mock set has 2,621 reviews with five planted complaint topics. The used tagger finds every planted complaint with precision and recall 1.00 for all five, tags no praise-only review, and adds no unplanted topics.

Every topic improved. Held-out F1 per topic now ranges from 0.83 (charging) and 0.74–0.76 (stopped working, support and warranty, connectivity, noise, accuracy) down to 0.52–0.59 (core function, software, not as described, setup, build quality, sound quality).

**What was compared** (same split; thresholds on the 20% threshold part, so the current tagger scores 0.57 here, not 0.58):

| Model | Micro F1 |
|---|---|
| Frozen MiniLM + linear heads (the previous approach) | 0.57 |
| Frozen mpnet-base + linear heads | 0.59 |
| Frozen bge-small + linear heads | 0.62 |
| Fine-tuned MiniLM | 0.64 |
| **Fine-tuned bge-small** | **0.67** |

**How good can it get?** Claude's two labelling passes over the same passages (whole passage, then sentence by sentence) agree at micro F1 0.82. That is a rough ceiling for any tagger trained on these labels. The current tagger is about two thirds of the way from the old one to that ceiling. More labelled sentences for the weakest topics (core function, not as described, setup) are the most likely next gain.

The base model, number of epochs and dropping the gate were chosen while looking at held-out scores (the per-epoch scores of the runs above). Treat the reported F1 as slightly optimistic.

**Limits:**
- The labels are *silver*: they come from an LLM, not from people. A human-labelled check is still the best next step.
- Absolute rates are approximate. Treat topic shares as relative signals, comparable over time and across products tagged by the same tagger version.
- Retagging the whole workspace runs every sentence through the encoder (about 340 sentences a second on 4 CPU cores). For the 325,581 demo passages that took 35 minutes (2,068 s of tagging). The encoder (130 MB) is downloaded on first use. New imports are tagged as they are loaded.

The labelled passages contain review text, so they stay in local, git-ignored files and are not committed.

## 2. Trends
`backend/services/topics.py` provides two views:
- `topic_summary`: topic shares for a scope.
- `monthly_trend`: per month, the reviews mentioning the topic out of all analysed reviews in scope.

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

**Replay on the demo workspace** (`scan --from 2021-01-01 --to 2023-09-01`, 33 monthly runs) produces **84 new alerts**, about 2–3 a month. 35 of them stayed significant in later runs and were reported as *continuing* instead of being alerted again. Example:

> **ALR-202110-d4a537f9**, stopped working, AGLUCKY countertop ice maker: 20.7% (40/193) of reviews in Jul–Sep 2021 vs 9.6% (30/312) in the baseline year · ×2.1 · p = 0.00043, q = 0.042 over 1,380 tests. Evidence: "Had it for maybe 2 weeks and it completely quit working", "This ice maker died after 6 months of use".

This is the same early-failure pattern that the earlier manual investigation found, now caught three months sooner. The previous taggers first alerted it in the January 2022 run (`ALR-202201-a8c474ad`: 34.8% (40/115) vs 17.2% (81/470), q = 0.014). That alert has an investigation (`INV-885103f09a`), so it was kept when the alerts were replayed; it is stored with the tagger version that produced it, and the new scans report it as *continuing* until August 2022.

Alert counts by tagger: passage-level 79, sentence-level with a complaint gate 91, fine-tuned encoder 84. The encoder tags fewer reviews with every topic (battery −32%, display −29%, leaks −49%, overheating −47%), which fits the lower praise false-positive rate measured above. Stopped working is the most common alert topic (29 of 84), then charging and support/warranty (8 each). There is no ground truth for the demo data, so these numbers show the effect of the tagger, not which is right; the mock connector below is the check with ground truth.

The demo data is historical and ends in September 2023, so every run takes an explicit `--as-of` (replay mode). FDR is controlled within each run, not across the 33 runs of a scan.

```bash
python scripts/alerts.py run --as-of 2022-01-01
python scripts/alerts.py scan --from 2021-01-01 --to 2023-09-01
python scripts/alerts.py list --status open
python scripts/alerts.py show ALR-202110-d4a537f9
python scripts/alerts.py investigate ALR-202201-a8c474ad   # status → investigating
python scripts/alerts.py dismiss ALR-...
```

`investigate` starts the LangGraph investigation (see [investigation_workflow.md](investigation_workflow.md)) with a fixed scope:
- the alert's product or category
- the recent window

The alert's counts, shares, ratio and q-value are passed to the analyst as `STATS.signal`. It may quote them, since the number verifier accepts them, and it says whether the retrieved reviews are consistent with them. The investigation also gets review counts and ratings for the alert's baseline window (see [investigation_workflow.md](investigation_workflow.md#baseline-window)).

The run pauses for human approval as usual, and the alert records the investigation id.

**Known gap:** the investigation does not yet receive the alert's baseline numbers, so its analysis cannot speak to the increase itself. Passing the alert statistics into the verified STATS block is planned.

## Reviews in Hinglish (Hindi and English mixed, or Hindi in English letters)
Measured with `python scripts/evaluate_hinglish.py` on `datasets/samples/hinglish_reviews.csv`: 100 short complaints, 5 for each topic, and 20
reviews without a complaint. All are invented, and each has an English twin with the same meaning. The labels were written before the first run.

| Share of 100 complaints | English twin | Hinglish |
|---|---|---|
| Found, as imported today (read as English and given the right topic) | **90%** | **7%** (95% interval 3% to 14%) |
| Read as English at all | 99% | 15% |
| Given the right topic if every review were read | 90% | 13% |

- **Two things fail, and both must be fixed.** Reading every review would lift 7% only to 13%, because the topic model was trained on English: it
  misses even "Sound quality bahut kharab hai." A perfect topic model alone would reach at most 15%, because the rest is never read.
  Of the 93 misses, 79 fail at both steps.
- **Other Hinglish text is read as English more often,** about 39% (`docs/data_sources.md`), so 7% may be low for real reviews. On this set,
  the topic model still limits it to 13%; on real Hinglish reviews nothing is measured yet.
- **No false alarms as imported today** in the 20 reviews without a complaint. That is few, so the true share could be up to 16%.
- **What it does not show:** the sentences are short, clear and written by one AI author. Real reviews are messier, so read the gap between the
  two columns, not the 90%: on real English passages the model finds 66% of complaints (above). A Hindi speaker has not checked the set yet.
  A review found two English twins (H007, H050) whose miss can be argued: 92% instead of 90%. The labels stay as written before the first run.

### Translating them into English first
A setting, off by default: `TRANSLATE_HINDI=true` (`docs/deployment.md`). On import, reviews in Hindi or Hinglish are translated on our own
server, and the topic model, the search and the reranker read the translation. People and the AI analyst get the customer's own words.
Translated reviews count in the totals too, so the rates stay right. The translator is
[indic-chat-mt-small](https://huggingface.co/altslate/indic-chat-mt-small), MIT licence.

| Share of the same 100 complaints found | |
|---|---|
| Without translation | 7% |
| **Translated, as the app does it** | **81%** (95% interval 72% to 87%) |
| The same in chat spelling ("nhi", "bhot", "h"; `--chat-spelling`) | **75%** (66% to 82%) |
| The English twins, about the most translation can reach | 90% |

Run it with `python scripts/evaluate_hinglish.py --translate`.

- **Which reviews are translated.** Only Hindi, because the translator garbles other languages and even English ("does not toot" became
  "doesn't break"). `is_hindi` needs one clearly Hindi word, or two that are also brands or words of another language ("Mila", "garam",
  "hai"). When Lingua is sure of another language, it needs two clear ones.

  | Measured once by hand | Taken for Hindi |
  |---|---|
  | This set / the same in chat spelling | 117 and 110 of 120 |
  | [PHINC](https://huggingface.co/datasets/LingoIITGN/PHINC) tweets, 7,020 (some are plain English) | 82% |
  | [COMI-LINGUA](https://huggingface.co/datasets/LingoIITGN/COMI-LINGUA), mixed text in English letters (2,476) / in Hindi letters (500) | 96% / 100% |
  | English reviews: electronics and appliances (42,549) / home, beauty, food, toys and baby products (28,046) | 1 / 1 |
  | Spanish, French and German reviews (7,467) | 0 |
  | Other languages, 500 texts each, not reviews | Urdu 16, Vietnamese 13, Swahili 7, Italian 3, the other 15 none |

  The words were chosen on other texts from the same sources: PHINC, the English reviews, the Spanish, French and German ones, and the 20
  languages. COMI-LINGUA was not used for choosing. Our 120 reviews are measured whole. The numbers for electronics and appliances were seen
  while choosing, so they are a little too good. A brand named with a clear Hindi word ("Mahina") can still make a short English review Hindi.
  Other languages in Hindi letters, such as Marathi, are taken for Hindi.
- **False alarms:** none in the 20 reviews without a complaint. That is few, so the true share could be up to 16%. With the setting on the
  model's card (4 beams, slower) it also finds 81, with 1 false alarm.
- **Two other free models did worse:** hinglish-translator-0.6b and hinglish2english-qwen2.5-1.5b (both Apache 2.0) each reached 73%, with
  1 and 4 false alarms of 20. NLLB-200 was left out, because its licence forbids commercial use.
- **It makes mistakes a customer would notice.** "Plug pighal gaya" (the plug melted) became "The plug has gone crazy." About 4 of the 81 hits
  are luck, as one AI reviewer judged: the topic is right, but the sentence is wrong. That is why the translation is never shown as a quote.
- **Cost:** 0.1 to 0.2 seconds a review on 2 to 4 processor cores, so about 3 minutes for 1,000, and 2.2 GB of extra memory. The free demo host
  has about 1 GB left (`docs/deployment.md`), so it stays off there.
- **Measured once by hand, not by the script:** the outside texts, the 4 beams, the other two models and the memory.
- **Not shown:** how it does on real Hinglish reviews, and how good real AI investigations are on them. The set has an AI author, and no
  Hindi speaker has checked it.
