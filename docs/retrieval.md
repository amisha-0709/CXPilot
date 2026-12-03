# Evidence storage and retrieval

Every insight CXPilot produces must point to real reviews. This layer stores reviews in Postgres and
finds the passages that support (or fail to support) a question.

## Storage (Postgres 16 + pgvector)
Tables, created by Alembic migration `0001`:

| Table | Key | Purpose |
|---|---|---|
| `workspaces` | workspace_id | Tenant boundary |
| `import_batches` | (workspace_id, import_batch_id) | Provenance: source, row counts, import summary, status |
| `products` | (workspace_id, product_id) | Product metadata, segment, first-available date |
| `reviews` | (workspace_id, review_id) | Unified review schema; original text never overwritten |
| `review_chunks` | (workspace_id, review_id, chunk_index) | 1–3 sentence passages with a 384-d embedding (HNSW index) and a full-text `tsvector` (GIN index) |

**Workspace isolation:** `workspace_id` is part of every primary and foreign key, and every query
function takes it as a required argument. The same review id in two workspaces is two separate records
(tested).

**Idempotent loads:** re-importing skips rows that already exist (`ON CONFLICT DO NOTHING`), so originals
are preserved and reruns are safe. Each import is recorded in `import_batches`.

## Retrieval pipeline
```
question ──► filters (workspace, product, segment, dates, rating, language)
          ├─► vector search over passages (MiniLM embeddings, cosine)
          └─► keyword search over passages (stemmed terms weighted by rarity)
                         │
                 reciprocal rank fusion → best passage per review
                         │
                 cross-encoder rerank → relevance score per passage
```

### Decisions and the measurements behind them (dev sample, 10,336 reviews)
| Decision | Why |
|---|---|
| Embed **passages**, not whole reviews | A single complaint in a long review was diluted: "battery drains fast" matched long laptop reviews at only ~0.28 similarity. Passages also give an exact excerpt with character offsets to cite. |
| **all-MiniLM-L6-v2** embeddings | Compared with BGE-small-en-v1.5 on 13,130 passages and 5 queries: similar result quality, MiniLM about 2× faster (289 vs 153 passages/s on 4 CPU cores). Batch size 32 was fastest. |
| **Hybrid** vector + keyword search | Vector search alone confused "battery drains" with water-drain complaints in appliances. |
| Keyword terms **weighted by rarity**, and terms in more than 20% of the filtered passages ignored | Inside the laptops segment, "laptop" matched generic "Great laptop" titles and pushed real complaints out. |
| **Cross-encoder rerank** (ms-marco-MiniLM-L-6-v2) | 0.3–0.7 s for 40 candidates. Moved the only real "screen cracked" and "overheats" complaints to the top. Its scores also flag weak evidence (strongly negative means not about the query). |

### Known limits
- Retrieval finds passages *about* a topic; it does not decide sentiment or aspect. Questions like
  "how many battery complaints" need the aspect tagging planned for the analytics step, not search counts.
- Questions phrased with ambiguous words still retrieve noise (for example "drains too fast" also matches
  "boots fast"). The investigation workflow should show relevance scores and say when evidence is weak.
- Quality here was judged by inspection of a few queries. A labelled retrieval benchmark is part of the
  evaluation work.

## Commands
```bash
alembic upgrade head
python scripts/load_sample.py                    # load the built sample + embed passages
python scripts/load_sample.py --skip-load --no-embed --search "screen cracked" --category smartphones
pytest                                           # DB tests use a throwaway cxpilot_test database
```
