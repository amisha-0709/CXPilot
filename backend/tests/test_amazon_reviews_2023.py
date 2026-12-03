"""Tests for the Amazon Reviews 2023 adapter. All records here are synthetic."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from backend.ingestion.datasets import amazon_reviews_2023 as amz
from backend.schemas.review import Product, Review

MANIFEST = json.loads(
    (Path(__file__).resolve().parents[2] / "datasets/manifests/amazon_reviews_2023.json").read_text()
)
SEGMENTS = amz.load_segments(MANIFEST)
NOW = datetime(2026, 12, 3, tzinfo=timezone.utc)


def meta(asin, categories, count, title="Acme Laptop 14", details=None, store="Acme"):
    return {
        "parent_asin": asin,
        "title": title,
        "categories": categories,
        "rating_number": count,
        "average_rating": 4.2,
        "store": store,
        "details": details or {},
    }


def raw_review(**over):
    base = {
        "rating": 2.0,
        "title": "Battery",
        "text": "Battery dies after three hours.<br />Fan is loud.",
        "images": [],
        "asin": "B0CHILD001",
        "parent_asin": "B0PARENT01",
        "user_id": "AUSER123",
        "timestamp": 1_650_000_000_000,
        "helpful_vote": 3,
        "verified_purchase": True,
    }
    base.update(over)
    return base


LAPTOP_PATH = ["Electronics", "Computers & Accessories", "Computers & Tablets", "Laptops"]


def test_manifest_records_rights_and_forbids_redistribution():
    assert MANIFEST["rights"]["licence"] == "none assigned"
    assert "Not permitted" in MANIFEST["rights"]["redistribution"]


@pytest.mark.parametrize(
    "path,expected",
    [
        (LAPTOP_PATH + ["Traditional Laptops"], "laptops"),
        (["Electronics", "Computers & Accessories", "Laptop Accessories", "Bags, Cases & Sleeves"], None),
        (["Cell Phones & Accessories", "Cell Phones"], "smartphones"),
        (["Cell Phones & Accessories", "Cases, Holsters & Sleeves", "Basic Cases"], None),
        (["Appliances", "Laundry Appliances", "Washers & Dryers"], "home_appliances"),
        (["Appliances", "Parts & Accessories", "Dryer Parts & Accessories"], None),
        ([], None),
        (None, None),
    ],
)
def test_match_segment_excludes_accessories_and_parts(path, expected):
    assert amz.match_segment(path, SEGMENTS) == expected


def test_selector_keeps_top_n_and_applies_filters():
    config = amz.SamplingConfig(2, 300, 1500, ("renewed",), "seed")
    sel = amz.ProductSelector([s for s in SEGMENTS if s.segment == "laptops"], config)
    sel.offer(meta("A", LAPTOP_PATH, 5000))
    sel.offer(meta("B", LAPTOP_PATH, 900))
    sel.offer(meta("C", LAPTOP_PATH, 7000))
    sel.offer(meta("D", LAPTOP_PATH, 299))  # below minimum
    sel.offer(meta("E", LAPTOP_PATH, 99999, title="Acme Laptop (Renewed)"))  # excluded term
    sel.offer(meta("F", ["Electronics", "Camera & Photo"], 99999))  # not a target segment
    chosen = sel.selected()
    assert set(chosen) == {"A", "C"}
    assert sel.seen == 6 and sel.eligible == 3


def test_map_product_extracts_brand_model_and_launch_date():
    p = amz.map_product(
        meta(
            "B0PARENT01",
            LAPTOP_PATH,
            "1234",
            details={"Brand": "Acme", "Item model number": "AC-14X", "Date First Available": "March 5, 2021"},
        ),
        "laptops",
        "demo",
    )
    Product.model_validate(p)
    assert p["product_id"] == "amz23-p-B0PARENT01"
    assert p["brand"] == "Acme" and p["product_model"] == "AC-14X"
    assert p["first_available_date"] == date(2021, 3, 5)
    assert p["source_rating_count"] == 1234


def test_map_product_falls_back_to_store_and_tolerates_bad_date():
    p = amz.map_product(meta("X", LAPTOP_PATH, 500, details={"Date First Available": "sometime"}), "laptops", "demo")
    assert p["brand"] == "Acme" and p["first_available_date"] is None and p["product_model"] is None


def test_map_review_preserves_original_text_and_pseudonymises_reviewer():
    product = amz.map_product(meta("B0PARENT01", LAPTOP_PATH, 500), "laptops", "demo")
    raw = raw_review()
    row = amz.map_review(
        raw, product, review_text_clean="Battery dies after three hours. Fan is loud.", word_count=8,
        imported_at=NOW, import_batch_id="b1", workspace_id="demo",
    )
    Review.model_validate(row)
    assert row["review_text"] == raw["text"]  # original kept verbatim
    assert "AUSER123" not in json.dumps(row, default=str)  # raw reviewer id not stored
    assert row["review_date"] == datetime.fromtimestamp(1_650_000_000, tz=timezone.utc)
    assert row["country"] is None and row["source"] == "amazon_reviews_2023"
    # deterministic ids
    again = amz.map_review(raw, product, review_text_clean="", word_count=0, imported_at=NOW,
                           import_batch_id="b2", workspace_id="demo")
    assert again["review_id"] == row["review_id"]


def test_keep_review_is_deterministic_and_close_to_target_rate():
    config = amz.SamplingConfig(20, 300, 1000, (), "seed")
    keys = [f"user{i}|asin|{i}" for i in range(20_000)]
    kept = [k for k in keys if amz.keep_review(k, 10_000, config)]
    assert 1800 <= len(kept) <= 2200  # ~10% of 20k
    assert kept == [k for k in keys if amz.keep_review(k, 10_000, config)]
    assert all(amz.keep_review(k, 900, config) for k in keys[:100])  # under cap: keep all


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        (dict(text_clean="", word_count=0, language="und", duplicate=False), ["empty_text", "language_undetermined"]),
        (dict(text_clean="Love it", word_count=2, language="und", duplicate=False), ["short_text", "language_undetermined"]),
        (dict(text_clean="Muy buena calidad del producto", word_count=5, language="es", duplicate=False), ["non_english"]),
        (dict(text_clean="Works great for the price", word_count=5, language="en", duplicate=True), ["duplicate_text_same_reviewer"]),
        (dict(text_clean="Works great for the price", word_count=5, language="en", duplicate=False), []),
    ],
)
def test_quality_flags(kwargs, expected):
    assert amz.quality_flags(**kwargs) == expected
