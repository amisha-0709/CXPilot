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
| language, language_confidence | Lingua, 12 candidate languages | `und` when text has fewer than 12 letters or confidence is below 0.6 |
| quality_flags | derived | empty_text, short_text, non_english, language_undetermined, duplicate_text_same_reviewer |

### Known limitations
- Reviews end in 2023, so trends and launches are historical replays, not live monitoring.
- The metadata's `rating_number` counts star ratings, often about 10× the written reviews in the file. Product selection uses it, but sampling uses the actual review-record count (`source_review_records`).
- Brand comes from the listing (`store`) when the details lack one; some listings use reseller names.
- Exact duplicate reviews are dropped. The same reviewer posting the same text twice is flagged, not removed.
