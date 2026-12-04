# Product Launch Pulse

How did customers react to a product in its first N days (default 90), compared with **normal for that category at the same age**?

## How "normal" is defined
**Peers** are the other products in the same category. Each peer is measured over **its own** first N days after launch.

A launch is therefore never compared with mature products, whose reviewers have used them for months, and every product's review volume is counted at the same age.

**Launch date** comes from one of two places:
- the listing's `first_available_date`;
- the first review date, used when the listing date is missing or reviews start more than 30 days before it. The report always shows which source it used.

A peer counts only if two conditions hold:
- its own window is complete in the data;
- it has at least 30 reviews in that window.

## Report states
| State | When | What is shown |
|---|---|---|
| `ok` | ≥ 30 launch reviews and ≥ 3 peers | launch vs normal for every metric, with a verdict |
| `no_baseline` | enough launch reviews, < 3 qualifying peers | launch figures only; explicitly says why there is no comparison |
| `insufficient_data` | < 30 launch reviews | counts only |

## Metrics and tests
- **Metrics:** the share of 1–3★ reviews and the share of reviews mentioning each complaint topic (see [topics_and_alerts.md](topics_and_alerts.md)). Average rating is shown for context.
- **Test:** each metric is a two-sided Fisher exact test of the launch against the pooled peers, with Benjamini–Hochberg across the report's metrics.
- **Peer range:** the per-peer min, median and max is shown next to the pooled rate, so one large peer cannot hide in the pooled number.
- **Verdicts:**
  - **worse than normal:** q ≤ 0.05, ratio ≥ 1.5 and at least 5 launch mentions. Up to 5 evidence reviews are attached.
  - **better than normal:** q ≤ 0.05 and ratio ≤ 1/1.5.
  - **in line:** everything else.
- **Replay:** `--as-of` replays a report part-way through the window, for example after 30 days. The peers are then measured over the same number of days.

Reports are stored in `launch_reports` (migration 0004) with every count, the rules and the tagger version.

## Usage
```bash
python scripts/launch_pulse.py candidates --category headphones
python scripts/launch_pulse.py report amz23-p-B0BMXP1S36             # first 90 days
python scripts/launch_pulse.py report amz23-p-B0BMXP1S36 --as-of 2020-06-21   # as it looked after 30 days
python scripts/launch_pulse.py show LP-16d199f3b0
python scripts/launch_pulse.py investigate LP-16d199f3b0 comfort_fit  # LangGraph investigation of one topic
```

## Demo results
**TOZO T12 earbuds** (`LP-16d199f3b0`), first 90 days, status `ok`:
- 97 reviews, 4.49★, against 6 headphone peers (438 reviews, 4.18★).
- **Nothing is flagged.** Comfort/fit is 13.4% (13/97) vs 13.5% (59/438), in line (q = 1). With the sentence-gate tagger it was 24.7% vs 18.9% (q = 0.54).
- **With the first, passage-level tagger, the same report flagged comfort/fit as worse than normal** (42.3% vs 25.6%, q = 0.04):
  - The investigation it launched (`INV-a6e9aae085`) found a *mixed* picture: real "falls out during exercise" complaints, but also several passages praising a secure fit. It proposed no action.
  - That praise was being counted as complaints. The sentence-level taggers no longer count it, and the flag went away. See [topics_and_alerts.md](topics_and_alerts.md).

**Popglory smartwatch** (`LP-4c3e9e0d6e`): battery complaints are **better than normal**, 4.5% (5/111) vs 25.9% (136/526), q = 1.2e-06, and so are app/software complaints, 9.0% (10/111) vs 21.9% (115/526), q = 0.015. With the first tagger battery was 15.3% vs 31.2% (q = 0.015), and with the sentence-gate tagger 9.0% vs 29.7% (q = 0.00003).

**Google Pixel 4a** (`LP-6bcf18c2a5`): `no_baseline`, because only 2 smartphone peers have 30 or more reviews in their first 90 days.

## Limits
- The demo sample keeps up to about 1,500 reviews per product across its whole life, so early-window volumes are small (typically 30–300 reviews). Most categories have only 3–12 qualifying peers.
- Topic rates inherit the tagger's precision (see topics doc). Read verdicts as "look here", and confirm with the investigation before acting.
- An investigation started from a report receives the launch and peer numbers for that topic (`STATS.signal`), so its answer can say whether the reviews support them.
