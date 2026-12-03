"""Import a company's own review export (CSV) into the unified schema.

Column names are matched case-insensitively against common aliases, so exports
from most review tools load without editing. Required: review text, review date,
and a product (id or name). Everything else is optional.

Rows are never silently changed: rows that cannot be used are rejected with a
reason, cleaned text is stored next to the original, and ids are deterministic,
so importing the same file twice inserts nothing new.
"""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from backend.ingestion.datasets.amazon_reviews_2023 import quality_flags
from backend.ingestion.language_detection import detect_languages
from backend.ingestion.text_cleaning import clean_text, normalise_for_dedup, word_count

SOURCE = "csv"
MAX_ROWS = 50_000

ALIASES: dict[str, tuple[str, ...]] = {
    "review_text": ("review_text", "text", "review", "body", "content", "comment", "review_body"),
    "review_date": ("review_date", "date", "created_at", "submitted_at", "timestamp", "review_time"),
    "product_id": ("product_id", "sku", "asin", "product_code", "item_id"),
    "product_name": ("product_name", "product", "item_name", "product_title"),
    "rating": ("rating", "stars", "star_rating", "score"),
    "review_title": ("review_title", "title", "headline", "summary"),
    "review_id": ("review_id", "id", "source_review_id"),
    "brand": ("brand", "manufacturer"),
    "product_category": ("product_category", "category", "segment"),
    "verified_purchase": ("verified_purchase", "verified"),
    "helpful_votes": ("helpful_votes", "helpful", "helpful_count"),
    "country": ("country", "country_code", "market"),
    "source_url": ("source_url", "url", "link"),
    "reviewer": ("reviewer", "author", "user_id", "reviewer_id", "customer_id"),
}


class CSVImportError(ValueError):
    pass


@dataclass
class ParsedCSV:
    products: list[dict] = field(default_factory=list)
    reviews: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)  # {"row": n, "reason": ...}
    column_map: dict[str, str] = field(default_factory=dict)


def _digest(value: str, n: int) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:n]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")[:60] or "uncategorised"


def map_columns(columns: list[str]) -> dict[str, str]:
    """canonical field -> column name in the file."""
    lower = {c.strip().lower(): c for c in columns}
    out = {}
    for canonical, names in ALIASES.items():
        for name in names:
            if name in lower:
                out[canonical] = lower[name]
                break
    missing = [f for f in ("review_text", "review_date") if f not in out]
    if "product_id" not in out and "product_name" not in out:
        missing.append("product_id or product_name")
    if missing:
        raise CSVImportError(f"missing required column(s): {', '.join(missing)}; found: {', '.join(columns)}")
    return out


def _value(row: pd.Series, cmap: dict[str, str], key: str) -> Any:
    col = cmap.get(key)
    if col is None:
        return None
    v = row[col]
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def _parse_date(v: Any) -> datetime | None:
    if v is None:
        return None
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()):
            n = float(v)
            ts = pd.Timestamp(n, unit="ms" if n > 1e11 else "s", tz="UTC")
        else:
            ts = pd.Timestamp(v)
            ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    except (ValueError, TypeError, OverflowError):
        return None
    return None if pd.isna(ts) else ts.to_pydatetime()


def _parse_rating(v: Any) -> float | None | str:
    if v is None:
        return None
    try:
        r = float(v)
    except (TypeError, ValueError):
        return "invalid"
    return r if 1 <= r <= 5 else "invalid"


def _parse_bool(v: Any) -> bool | None:
    if v is None:
        return None
    s = str(v).strip().lower()
    return True if s in ("true", "yes", "y", "1") else False if s in ("false", "no", "n", "0") else None


def parse_csv(
    data: bytes,
    *,
    workspace_id: str,
    import_batch_id: str,
    default_category: str | None = None,
    now: datetime | None = None,
) -> ParsedCSV:
    try:
        df = pd.read_csv(io.BytesIO(data), dtype=str, keep_default_na=False, na_values=[""], encoding="utf-8-sig")
    except Exception as exc:  # pandas raises several types for malformed files
        raise CSVImportError(f"could not read CSV: {exc}") from exc
    if len(df) > MAX_ROWS:
        raise CSVImportError(f"file has {len(df)} rows; the limit per upload is {MAX_ROWS}")
    cmap = map_columns(list(df.columns))
    out = ParsedCSV(column_map=cmap)
    now = now or datetime.now(timezone.utc)
    products: dict[str, dict] = {}
    seen_ids: set[str] = set()
    seen_text: set[tuple[str, str]] = set()
    pending: list[tuple[dict, bool]] = []

    for i, row in df.iterrows():
        line = int(i) + 2  # 1-based, after the header
        text = _value(row, cmap, "review_text")
        if not text:
            out.rejected.append({"row": line, "reason": "empty review text"})
            continue
        when = _parse_date(_value(row, cmap, "review_date"))
        if when is None:
            out.rejected.append({"row": line, "reason": "missing or unreadable review date"})
            continue
        rating = _parse_rating(_value(row, cmap, "rating"))
        if rating == "invalid":
            out.rejected.append({"row": line, "reason": "rating must be a number from 1 to 5"})
            continue
        name = _value(row, cmap, "product_name")
        raw_pid = _value(row, cmap, "product_id") or _slug(name)
        product_id = f"csv-p-{_digest(f'{workspace_id}|{raw_pid}', 16)}"
        category = _slug(_value(row, cmap, "product_category") or default_category or "uncategorised")
        if product_id not in products:
            products[product_id] = {
                "product_id": product_id,
                "source": SOURCE,
                "source_product_id": str(raw_pid),
                "product_name": name,
                "brand": _value(row, cmap, "brand"),
                "product_category": category,
                "source_category_path": [],
                "product_model": None,
                "first_available_date": None,
                "source_average_rating": None,
                "source_rating_count": None,
                "source_review_records": 0,
                "workspace_id": workspace_id,
            }
        products[product_id]["source_review_records"] += 1
        source_review_id = _value(row, cmap, "review_id") or f"{raw_pid}|{when.isoformat()}|{_digest(text, 12)}"
        review_id = f"csv-r-{_digest(f'{workspace_id}|{source_review_id}', 20)}"
        if review_id in seen_ids:
            out.rejected.append({"row": line, "reason": "duplicate of an earlier row in this file"})
            continue
        seen_ids.add(review_id)
        clean = clean_text(text)
        reviewer = _value(row, cmap, "reviewer")
        reviewer_hash = _digest(str(reviewer), 16) if reviewer else None
        dkey = (reviewer_hash or "", normalise_for_dedup(clean))
        duplicate = bool(reviewer_hash and dkey[1]) and dkey in seen_text
        seen_text.add(dkey)
        country = _value(row, cmap, "country")
        helpful = _value(row, cmap, "helpful_votes")
        pending.append(
            (
                {
                    "review_id": review_id,
                    "source_review_id": str(source_review_id)[:300],
                    "review_text": text,
                    "review_text_clean": clean,
                    "review_title": _value(row, cmap, "review_title"),
                    "rating": rating,
                    "review_date": when,
                    "product_id": product_id,
                    "product_name": name,
                    "brand": products[product_id]["brand"],
                    "product_category": category,
                    "product_model": None,
                    "product_version": None,
                    "country": country.upper()[:2] if country and len(country) == 2 else None,
                    "language": "und",
                    "language_confidence": None,
                    "source": SOURCE,
                    "verified_purchase": _parse_bool(_value(row, cmap, "verified_purchase")),
                    "helpful_votes": int(float(helpful)) if helpful and str(helpful).replace(".", "", 1).isdigit() else None,
                    "source_url": _value(row, cmap, "source_url"),
                    "reviewer_hash": reviewer_hash,
                    "word_count": word_count(clean),
                    "quality_flags": [],
                    "imported_at": now,
                    "import_batch_id": import_batch_id,
                    "workspace_id": workspace_id,
                    # Original row minus the reviewer identity, which is stored only as a hash.
                    "source_payload": {k: v for k, v in row.items() if v == v and k != cmap.get("reviewer")},
                },
                duplicate,
            )
        )

    languages = detect_languages([r["review_text_clean"] for r, _ in pending]) if pending else []
    for (r, duplicate), lang in zip(pending, languages):
        r["language"], r["language_confidence"] = lang.language, lang.confidence
        r["quality_flags"] = quality_flags(
            text_clean=r["review_text_clean"], word_count=r["word_count"], language=lang.language, duplicate=duplicate
        )
        out.reviews.append(r)
    out.products = list(products.values())
    return out
