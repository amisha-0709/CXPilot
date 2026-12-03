#!/usr/bin/env python3
"""Build the CXPilot demo sample from Amazon Reviews 2023 (research use only).

Streams the public JSONL files from Hugging Face (nothing large is kept on disk),
selects the most-reviewed products per segment defined in the manifest, keeps a
deterministic sample of their reviews, maps them to the unified schema and
writes Parquet files plus an import summary.

    python scripts/build_amazon_sample.py                     # full build (~30 min)
    python scripts/build_amazon_sample.py --max-lines 200000  # quick dev build

Output goes to datasets/processed/ which is git-ignored: the data must not be
committed or redistributed (see the manifest's rights section).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from backend.ingestion.datasets import amazon_reviews_2023 as amz  # noqa: E402
from backend.ingestion.language_detection import detect_languages  # noqa: E402
from backend.ingestion.text_cleaning import (  # noqa: E402
    clean_text,
    normalise_for_dedup,
    word_count,
)
from backend.schemas.review import Product, Review  # noqa: E402

DEFAULT_MANIFEST = ROOT / "datasets/manifests/amazon_reviews_2023.json"
DEFAULT_OUT = ROOT / "datasets/processed/amazon_reviews_2023_sample"


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def stream_jsonl(location: str, max_lines: int | None, retries: int = 6) -> Iterator[dict]:
    """Yield JSON objects from a local path or URL, resuming on dropped connections."""
    if not location.startswith("http"):
        with open(location, "rb") as fh:
            for i, line in enumerate(fh):
                if max_lines is not None and i >= max_lines:
                    return
                yield json.loads(line)
        return

    offset, lines, attempt, partial = 0, 0, 0, b""
    while True:
        req = urllib.request.Request(location, headers={"User-Agent": "cxpilot-dataset-builder"})
        if offset:
            req.add_header("Range", f"bytes={offset}-")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                if offset and resp.status != 206:
                    raise RuntimeError("server ignored Range request; cannot resume safely")
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        if partial.strip():
                            yield json.loads(partial)
                        return
                    offset += len(chunk)
                    attempt = 0
                    parts = (partial + chunk).split(b"\n")
                    partial = parts.pop()
                    for line in parts:
                        if not line.strip():
                            continue
                        yield json.loads(line)
                        lines += 1
                        if max_lines is not None and lines >= max_lines:
                            return
        except (OSError, RuntimeError) as exc:  # network drop: resume from offset
            attempt += 1
            if attempt > retries:
                raise
            wait = min(60, 2**attempt)
            log(f"  stream interrupted ({exc}); resuming at byte {offset:,} in {wait}s")
            time.sleep(wait)


def file_location(template: str, category: str, source_dir: Path | None, meta: bool) -> str:
    if source_dir:
        name = f"meta_{category}.jsonl" if meta else f"{category}.jsonl"
        return str(source_dir / name)
    return template.format(category=category)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--source-dir", type=Path, help="Use local copies of the JSONL files instead of streaming")
    ap.add_argument("--max-lines", type=int, help="Read at most N lines per file (quick, biased dev build)")
    ap.add_argument("--segments", nargs="*", help="Only build these segments")
    ap.add_argument("--workspace-id", default="demo")
    args = ap.parse_args()

    started = time.time()
    manifest = json.loads(args.manifest.read_text())
    segments = amz.load_segments(manifest)
    if args.segments:
        segments = [s for s in segments if s.segment in set(args.segments)]
    config = amz.load_sampling(manifest)
    imported_at = datetime.now(timezone.utc)
    batch_id = f"{amz.ID_PREFIX}-{imported_at:%Y%m%dT%H%M%SZ}"

    by_file: dict[str, list[amz.Segment]] = defaultdict(list)
    for seg in segments:
        by_file[seg.category_file].append(seg)

    products: dict[str, dict] = {}
    raw_reviews: list[tuple[dict, dict]] = []
    source_stats: dict[str, dict] = {}

    for category, segs in by_file.items():
        # Pass 1: choose products from metadata.
        selector = amz.ProductSelector(segs, config)
        meta_loc = file_location(manifest["files"]["meta_url"], category, args.source_dir, meta=True)
        log(f"{category}: scanning product metadata")
        for meta in stream_jsonl(meta_loc, args.max_lines):
            selector.offer(meta)
        chosen = selector.selected()
        for asin, (segment, meta) in chosen.items():
            products[asin] = amz.map_product(meta, segment, args.workspace_id)
        log(f"{category}: {selector.seen:,} products scanned, {selector.eligible:,} eligible, {len(chosen)} selected")

        # Pass 2: collect sampled reviews for the chosen products.
        rev_loc = file_location(manifest["files"]["reviews_url"], category, args.source_dir, meta=False)
        log(f"{category}: scanning reviews")
        scanned = matched = 0
        # Collect every review of the chosen products first: the metadata's rating_number
        # counts star ratings (often ~10x the written reviews), so the sampling rate must
        # use the actual number of review records per product.
        per_product: dict[str, list[dict]] = defaultdict(list)
        for raw in stream_jsonl(rev_loc, args.max_lines):
            scanned += 1
            if scanned % 2_000_000 == 0:
                log(f"  {scanned:,} reviews scanned, {matched:,} for selected products")
            asin = raw.get("parent_asin")
            if asin not in chosen:
                continue
            matched += 1
            raw["image_count"] = len(raw.pop("images", None) or [])
            per_product[asin].append(raw)
        for asin, items in per_product.items():
            products[asin]["source_review_records"] = len(items)
            for raw in items:
                if amz.keep_review(amz.source_review_key(raw), len(items), config):
                    raw_reviews.append((raw, products[asin]))
        del per_product
        source_stats[category] = {
            "meta_products_scanned": selector.seen,
            "eligible_products": selector.eligible,
            "selected_products": len(chosen),
            "reviews_scanned": scanned,
            "reviews_for_selected_products": matched,
        }
        log(f"{category}: {scanned:,} reviews scanned, {matched:,} for selected products")

    # Map, de-duplicate, detect language, flag quality.
    log(f"mapping {len(raw_reviews):,} sampled reviews")
    rows: list[dict] = []
    seen_keys: set[str] = set()
    seen_text: set[tuple[str, str]] = set()
    dropped_exact = 0
    dup_flags: list[bool] = []
    for raw, product in raw_reviews:
        key = amz.source_review_key(raw)
        if key in seen_keys:
            dropped_exact += 1
            continue
        seen_keys.add(key)
        text = clean_text(raw.get("text"))
        row = amz.map_review(
            raw,
            product,
            review_text_clean=text,
            word_count=word_count(text),
            imported_at=imported_at,
            import_batch_id=batch_id,
            workspace_id=args.workspace_id,
        )
        norm = normalise_for_dedup(text)
        dkey = (row["reviewer_hash"], norm)
        dup_flags.append(bool(norm) and dkey in seen_text)
        seen_text.add(dkey)
        rows.append(row)

    log("detecting language")
    for start in range(0, len(rows), 20_000):
        chunk = rows[start : start + 20_000]
        for row, res in zip(chunk, detect_languages([r["review_text_clean"] for r in chunk])):
            row["language"], row["language_confidence"] = res.language, res.confidence
    for row, dup in zip(rows, dup_flags):
        row["quality_flags"] = amz.quality_flags(
            text_clean=row["review_text_clean"],
            word_count=row["word_count"],
            language=row["language"],
            duplicate=dup,
        )

    log("validating against unified schema")
    for row in rows:
        Review.model_validate(row)
    kept_product_ids = {r["product_id"] for r in rows}
    product_rows = [p for p in products.values() if p["product_id"] in kept_product_ids]
    for p in product_rows:
        Product.model_validate(p)

    # Write outputs.
    args.out_dir.mkdir(parents=True, exist_ok=True)
    rdf = pd.DataFrame(rows)
    rdf["source_payload"] = rdf["source_payload"].map(json.dumps)
    pdf = pd.DataFrame(product_rows)
    rdf.to_parquet(args.out_dir / "reviews.parquet", index=False)
    pdf.to_parquet(args.out_dir / "products.parquet", index=False)

    flag_counts = Counter(f for r in rows for f in r["quality_flags"])
    per_product = rdf.groupby("product_id").size()
    summary = {
        "dataset_id": manifest["dataset_id"],
        "import_batch_id": batch_id,
        "imported_at": imported_at.isoformat(),
        "workspace_id": args.workspace_id,
        "build_mode": "dev (max-lines, biased prefix)" if args.max_lines else "full",
        "max_lines_per_file": args.max_lines,
        "sampling": manifest["sampling"],
        "rights": manifest["rights"],
        "source_files": source_stats,
        "products": len(product_rows),
        "products_per_segment": pdf["product_category"].value_counts().to_dict() if len(pdf) else {},
        "reviews": len(rows),
        "reviews_per_segment": rdf["product_category"].value_counts().to_dict() if len(rdf) else {},
        "reviews_per_product": {
            "min": int(per_product.min()) if len(per_product) else 0,
            "median": float(per_product.median()) if len(per_product) else 0,
            "max": int(per_product.max()) if len(per_product) else 0,
        },
        "dropped_exact_duplicates": dropped_exact,
        "review_date_range": [
            str(rdf["review_date"].min()) if len(rdf) else None,
            str(rdf["review_date"].max()) if len(rdf) else None,
        ],
        "language_distribution": rdf["language"].value_counts(normalize=True).round(4).to_dict() if len(rdf) else {},
        "rating_distribution": rdf["rating"].value_counts(normalize=True).sort_index().round(4).to_dict() if len(rdf) else {},
        "quality_flag_counts": dict(flag_counts),
        "missing_metadata": {
            "brand": int(pdf["brand"].isna().sum()) if len(pdf) else 0,
            "product_model": int(pdf["product_model"].isna().sum()) if len(pdf) else 0,
            "first_available_date": int(pdf["first_available_date"].isna().sum()) if len(pdf) else 0,
            "country": "not provided by source",
        },
        "elapsed_seconds": round(time.time() - started, 1),
    }
    (args.out_dir / "import_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    log(f"done: {len(product_rows)} products, {len(rows):,} reviews -> {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
