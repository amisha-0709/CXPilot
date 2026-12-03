"""Adapter for the Amazon Reviews 2023 research dataset.

Pure functions only (no I/O) so they can be unit-tested with synthetic records.
The streaming/CLI layer lives in ``scripts/build_amazon_sample.py``.
"""

from __future__ import annotations

import hashlib
import heapq
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Iterable

SOURCE = "amazon_reviews_2023"
ID_PREFIX = "amz23"

_MODEL_KEYS = ("Item model number", "Model Name", "Model Number", "Model")
_BRAND_KEYS = ("Brand", "Brand Name", "Manufacturer")
_DATE_KEYS = ("Date First Available", "Date first available at Amazon.com")


@dataclass(frozen=True)
class Segment:
    segment: str
    category_file: str
    path_prefixes: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class SamplingConfig:
    products_per_segment: int
    min_source_rating_count: int
    max_reviews_per_product: int
    exclude_title_terms: tuple[str, ...]
    seed: str


def load_segments(manifest: dict) -> list[Segment]:
    return [
        Segment(s["segment"], s["category_file"], tuple(tuple(p) for p in s["path_prefixes"]))
        for s in manifest["segments"]
    ]


def load_sampling(manifest: dict) -> SamplingConfig:
    s = manifest["sampling"]
    return SamplingConfig(
        products_per_segment=int(s["products_per_segment"]),
        min_source_rating_count=int(s["min_source_rating_count"]),
        max_reviews_per_product=int(s["max_reviews_per_product"]),
        exclude_title_terms=tuple(t.lower() for t in s["exclude_title_terms"]),
        seed=s["seed"],
    )


# ---------------------------------------------------------------- products


def match_segment(categories: list[str] | None, segments: Iterable[Segment]) -> str | None:
    """Return the first segment whose path prefix matches the product's category path."""
    path = tuple(categories or ())
    for seg in segments:
        for prefix in seg.path_prefixes:
            if path[: len(prefix)] == prefix:
                return seg.segment
    return None


def _first(details: dict, keys: tuple[str, ...]) -> str | None:
    for k in keys:
        v = details.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def parse_first_available(details: dict) -> date | None:
    raw = _first(details, _DATE_KEYS)
    if not raw:
        return None
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def _to_int(v: Any) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _to_float(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def product_id_for(parent_asin: str) -> str:
    return f"{ID_PREFIX}-p-{parent_asin}"


def map_product(meta: dict, segment: str, workspace_id: str) -> dict:
    details = meta.get("details") or {}
    brand = _first(details, _BRAND_KEYS) or (meta.get("store") or None)
    return {
        "product_id": product_id_for(meta["parent_asin"]),
        "source": SOURCE,
        "source_product_id": meta["parent_asin"],
        "product_name": meta.get("title") or None,
        "brand": brand,
        "product_category": segment,
        "source_category_path": list(meta.get("categories") or []),
        "product_model": _first(details, _MODEL_KEYS),
        "first_available_date": parse_first_available(details),
        "source_average_rating": _to_float(meta.get("average_rating")),
        "source_rating_count": _to_int(meta.get("rating_number")),
        "workspace_id": workspace_id,
    }


@dataclass
class ProductSelector:
    """Keeps the top-N most-reviewed eligible products per segment while streaming metadata."""

    segments: list[Segment]
    config: SamplingConfig
    _heaps: dict[str, list[tuple[int, str, dict]]] = field(default_factory=dict)
    seen: int = 0
    eligible: int = 0

    def offer(self, meta: dict) -> None:
        self.seen += 1
        segment = match_segment(meta.get("categories"), self.segments)
        if segment is None:
            return
        count = _to_int(meta.get("rating_number")) or 0
        title = (meta.get("title") or "").lower()
        if count < self.config.min_source_rating_count or not title:
            return
        if any(term in title for term in self.config.exclude_title_terms):
            return
        self.eligible += 1
        heap = self._heaps.setdefault(segment, [])
        item = (count, meta["parent_asin"], meta)
        if len(heap) < self.config.products_per_segment:
            heapq.heappush(heap, item)
        elif item[:2] > heap[0][:2]:
            heapq.heapreplace(heap, item)

    def selected(self) -> dict[str, tuple[str, dict]]:
        """parent_asin -> (segment, meta)"""
        out: dict[str, tuple[str, dict]] = {}
        for segment, heap in self._heaps.items():
            for _, asin, meta in heap:
                out[asin] = (segment, meta)
        return out


# ----------------------------------------------------------------- reviews


def source_review_key(raw: dict) -> str:
    """Amazon Reviews 2023 has no review id; (user, asin, timestamp) identifies a review."""
    return f"{raw['user_id']}|{raw['asin']}|{raw['timestamp']}"


def _digest(value: str, n: int) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:n]


def keep_review(key: str, review_records: int | None, config: SamplingConfig) -> bool:
    """Deterministic, time-uniform down-sampling to roughly max_reviews_per_product.

    ``review_records`` must be the product's actual number of review records in the
    source file, not the metadata's rating_number (which counts star ratings).
    """
    total = review_records or 0
    if total <= config.max_reviews_per_product:
        return True
    rate = config.max_reviews_per_product / total
    bucket = int(_digest(f"{config.seed}|{key}", 8), 16) / 0xFFFFFFFF
    return bucket < rate


def map_review(
    raw: dict,
    product: dict,
    *,
    review_text_clean: str,
    word_count: int,
    imported_at: datetime,
    import_batch_id: str,
    workspace_id: str,
) -> dict:
    key = source_review_key(raw)
    reviewer = _digest(raw["user_id"], 16)
    title = (raw.get("title") or "").strip() or None
    return {
        "review_id": f"{ID_PREFIX}-r-{_digest(key, 20)}",
        # Pseudonymised form of the source key: the raw reviewer id is not stored.
        "source_review_id": f"{reviewer}|{raw['asin']}|{raw['timestamp']}",
        "review_text": raw.get("text") or "",
        "review_text_clean": review_text_clean,
        "review_title": title,
        "rating": _to_float(raw.get("rating")),
        "review_date": datetime.fromtimestamp(int(raw["timestamp"]) / 1000, tz=timezone.utc),
        "product_id": product["product_id"],
        "product_name": product["product_name"],
        "brand": product["brand"],
        "product_category": product["product_category"],
        "product_model": product["product_model"],
        "product_version": None,
        "country": None,
        "language": "und",
        "language_confidence": None,
        "source": SOURCE,
        "verified_purchase": raw.get("verified_purchase"),
        "helpful_votes": _to_int(raw.get("helpful_vote")),
        "source_url": None,
        "reviewer_hash": reviewer,
        "word_count": word_count,
        "quality_flags": [],
        "imported_at": imported_at,
        "import_batch_id": import_batch_id,
        "workspace_id": workspace_id,
        "source_payload": {
            "asin": raw.get("asin"),
            "parent_asin": raw.get("parent_asin"),
            "image_count": raw.get("image_count", len(raw.get("images") or [])),
            "product_page": f"https://www.amazon.com/dp/{raw.get('parent_asin')}",
        },
    }


def quality_flags(
    *, text_clean: str, word_count: int, language: str, duplicate: bool
) -> list[str]:
    flags: list[str] = []
    if not text_clean:
        flags.append("empty_text")
    elif word_count <= 3:
        flags.append("short_text")
    if language == "und":
        flags.append("language_undetermined")
    elif language != "en":
        flags.append("non_english")
    if duplicate:
        flags.append("duplicate_text_same_reviewer")
    return flags
