#!/usr/bin/env python3
"""Load a built review sample into Postgres and compute embeddings.

    alembic upgrade head
    python scripts/load_sample.py                         # load + embed the Amazon sample
    python scripts/load_sample.py --no-embed              # load only
    python scripts/load_sample.py --skip-load --search "battery drains fast" --category laptops
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from backend.database.session import session_scope  # noqa: E402
from backend.intelligence.embeddings import get_embedder  # noqa: E402
from backend.intelligence.reranking import get_reranker  # noqa: E402
from backend.services import review_store  # noqa: E402

DEFAULT_DIR = ROOT / "datasets/processed/amazon_reviews_2023_sample"


def _records(df: pd.DataFrame) -> list[dict]:
    df = df.astype(object).where(pd.notna(df), None)
    out = df.to_dict(orient="records")
    for row in out:
        for k, v in row.items():
            if hasattr(v, "tolist"):  # numpy arrays from Parquet list columns
                row[k] = v.tolist()
            elif hasattr(v, "to_pydatetime"):
                row[k] = v.to_pydatetime()
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument("--skip-load", action="store_true", help="Only embed and/or search")
    ap.add_argument("--no-embed", action="store_true")
    ap.add_argument("--search", help="Run a test semantic search after loading")
    ap.add_argument("--category")
    ap.add_argument("--workspace-id", default="demo")
    args = ap.parse_args()

    if not args.skip_load:
        summary = json.loads((args.dir / "import_summary.json").read_text())
        products = _records(pd.read_parquet(args.dir / "products.parquet"))
        reviews = _records(pd.read_parquet(args.dir / "reviews.parquet"))
        workspace_id = summary["workspace_id"]
        if workspace_id != args.workspace_id:
            print(f"sample was built for workspace {workspace_id!r}, not {args.workspace_id!r}")
            return 1
        t = time.time()
        with session_scope() as s:
            batch = review_store.load_batch(
                s,
                workspace_id=workspace_id,
                import_batch_id=summary["import_batch_id"],
                source="amazon_reviews_2023",
                dataset_id=summary["dataset_id"],
                products=products,
                reviews=reviews,
                summary=summary,
            )
            print(
                f"import {batch.import_batch_id}: {batch.rows_inserted:,} inserted, "
                f"{batch.rows_skipped_existing:,} already present ({time.time() - t:.0f}s)"
            )

    if not args.no_embed:
        embedder = get_embedder()
        t, total = time.time(), 0
        while True:
            with session_scope() as s:  # commit every chunk so progress survives interruption
                n = review_store.embed_missing(s, args.workspace_id, embedder, limit=5000)
            if not n:
                break
            total += n
            print(f"  embedded {total:,} reviews ({total / (time.time() - t):.0f}/s)", flush=True)

    with session_scope() as s:
        print("workspace", args.workspace_id, review_store.workspace_counts(s, args.workspace_id))
        if args.search:
            hits = review_store.search_reviews(
                s, args.workspace_id, args.search, get_embedder(), product_category=args.category, k=5,
                reranker=get_reranker(),
            )
            for h in hits:
                print(f"- [{h.review_id}] rel={h.relevance:.2f} {h.rating}★ {h.product_name[:40]!r}: {h.excerpt[:140]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
