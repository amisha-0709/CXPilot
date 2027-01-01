# Data sources

## Amazon Reviews 2023 (demo data, research use only)

Real Amazon.com reviews published by McAuley Lab (UC San Diego). CXPilot uses a sample of it for
the MVP demo. The full record lives in
[`datasets/manifests/amazon_reviews_2023.json`](../datasets/manifests/amazon_reviews_2023.json).

**Rights.** The dataset's authors assign no licence and describe it as made available primarily for
research ([statement](https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023/discussions/1)).
So CXPilot uses it only for research and non-commercial portfolio demos, and never commits or
redistributes the review data. The build script and manifest are the reproducible record.
Commercial use must rely on customer-owned exports (CSV) or authorised connectors.

**We do not scrape Amazon.** Amazon's Conditions of Use prohibit robots and data extraction.

### What the sample contains
Eight product segments: laptops, tablets, headphones, smartwatches, computer peripherals,
smartphones, phone chargers, and home appliances (whole units, not spare parts). Segments come from
Amazon's own category paths; accessories, cases, parts and renewed/refurbished listings are excluded.

For each segment the 20 most-reviewed products (at least 300 ratings) are selected from the product
metadata. Each selected product's reviews are then down-sampled to about 1,500 using a deterministic
hash, so every time period is represented proportionally. Re-running gives the same sample.

### How to build it
```bash
pip install -r requirements.txt
python scripts/build_amazon_sample.py                     # full build, ~40 min, streams ~35 GB
python scripts/build_amazon_sample.py --max-lines 200000  # quick, small and biased (dev only)
```
Output (git-ignored) goes to `datasets/processed/amazon_reviews_2023_sample/`:
- `products.parquet`: one row per product (brand, model, segment, category path, first-available date)
- `reviews.parquet`: one row per review in the unified schema
- `import_summary.json`: counts, date range, language and rating distributions, quality flags, missing metadata

### Mapping to the unified schema
| Unified field | Source | Note |
|---|---|---|
| review_id | hash of (user_id, asin, timestamp) | The source has no review id |
| source_review_id | reviewer_hash, asin, timestamp | Raw reviewer id is not stored |
| review_text | text | Original, unmodified |
| review_text_clean | text | `<br />`, HTML and `[[VIDEOID:…]]` removed |
| rating, review_title, verified_purchase, helpful_votes | rating, title, verified_purchase, helpful_vote | |
| review_date | timestamp (ms, UTC) | |
| product_id, product_name, brand, product_model | parent_asin, meta title, details Brand / store, details model number | |
| product_category | manifest segment | |
| first_available_date (product) | details "Date First Available" | Proxy for launch date (Launch Pulse) |
| product_version | none | The source has no version field |
| country | none | Not provided; never inferred from language |
| language, language_confidence | Lingua, 12 candidate languages | confidence of 0.6, or for short text clear signs of English (below); otherwise `und` |
| quality_flags | derived | empty_text, short_text, non_english, language_undetermined, duplicate_text_same_reviewer |

### Language of short reviews
Lingua alone is unsure about short text, so a fixed confidence limit of 0.6 lost one in six short complaints. A short text now also counts
as English when it has everyday words only English uses ("not", "my", "doesn't"), or when English is at least twice as likely as the second
guess. A Hindi word written in English letters switches this off. Share of texts labelled English, on data not used to choose the rule:

| Texts of at most 60 characters, 12 letters or more | Before | Now |
|---|---|---|
| English, 1 to 3 stars (691, Amazon Reviews 2023, Electronics) | 84.4% | 98.0% |
| English review titles (2,902, Amazon multilingual reviews) | 74.7% | 95.0% |
| Spanish, French and German review titles (8,429) | 0.1% | 0.3% |
| Hindi in English letters, film chat (793, any length) | 39.0% | 39.2% |
| Hindi in English letters, voice commands (1,473, any length) | 38.4% | 39.4% |

Under 12 letters, 42 of 118 low-star reviews now count ("Did not fit"); one- and two-word ones without a clear English word ("Junk", "Poor
quality") are still `und`.

The Hindi word list cannot be complete, so single short Hindi reviews can still slip through. And the last two rows show an older weakness this
does not fix: text that mixes Hindi and English is often labelled English, because Lingua is sure of it ("Delivery late thi": 0.91). The label is set at import, so reviews stored
before this change keep the old one.

### Known limitations
- Reviews end in 2023, so trends and launches are historical replays, not live monitoring.
- The metadata's `rating_number` counts star ratings, often about 10× the written reviews in the file. Product selection uses it, but sampling uses the actual review-record count (`source_review_records`).
- Brand comes from the listing (`store`) when the details lack one; some listings use reseller names.
- Exact duplicate reviews are dropped. The same reviewer posting the same text twice is flagged, not removed.
