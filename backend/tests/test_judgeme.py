"""Judge.me connector: a fake server that answers in the shape of https://judge.me/api/docs."""

from __future__ import annotations

import json
import uuid
from datetime import date

import httpx
import pytest
from sqlalchemy import select

from backend.connectors import judgeme
from backend.connectors.judgeme import JudgeMeConnector, JudgeMeError, JudgeMeInputError, normalise_shop_domain
from backend.database.models import ImportBatch
from backend.database.session import session_scope
from backend.schemas.review import Product, Review
from backend.tests.test_api import client  # noqa: F401  (fixture)

TOKEN = "private-token-123"
SHOP = "acme.myshopify.com"
ALL = {"since": date(2000, 1, 1), "until": date(2030, 1, 1), "import_batch_id": "b1"}


def review(id: int, **over) -> dict:
    return {
        "id": id, "title": "Too loud", "body": f"It is loud and annoying at night, unit {id}.", "rating": 2,
        "pinned": False, "product_external_id": 9001, "product_title": "Acme Fan", "product_handle": "acme-fan",
        "reviewer": {"id": 500 + id, "external_id": 77, "email": f"buyer{id}@example.com", "name": "Asha Buyer",
                     "phone": "+15550100", "tags": []},
        "source": "email", "curated": "ok", "hidden": False, "verified": "buyer", "verified_buyer": True,
        "imported": False, "created_at": "2026-03-05T10:00:00+00:00", "updated_at": "2026-03-06T10:00:00+00:00",
        "ip_address": "203.0.113.9", "has_published_pictures": False, "has_published_videos": False, "pictures": [],
    } | over


class FakeJudgeMe:
    """Serves ``reviews`` in pages of at most ``page_size``; ``failures`` are answered first."""

    def __init__(self, reviews, page_size=2, failures=()):
        self.reviews, self.page_size, self.failures, self.requests = reviews, page_size, list(failures), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failures:
            f = self.failures.pop(0)
            if isinstance(f, Exception):
                raise f
            return f
        if request.headers.get("x-api-token") != TOKEN or request.url.params["shop_domain"] != SHOP:
            return httpx.Response(401, json={"error": "Failed to authenticate. Shop domain or Api Token is wrong"})
        page, size = int(request.url.params["page"]), min(self.page_size, int(request.url.params["per_page"]))
        return httpx.Response(200, json={"current_page": page, "per_page": size,
                                         "reviews": self.reviews[(page - 1) * size : page * size]})

    def http(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def connector(server, token=TOKEN, **kw):
    waits: list[float] = []
    return JudgeMeConnector(SHOP, token, client=server.http(), sleep=waits.append, **kw), waits


def test_reads_every_page_even_when_the_server_caps_the_page_size():
    server = FakeJudgeMe([review(i) for i in range(1, 6)], page_size=2)  # we ask for 100, it gives 2
    c, _ = connector(server, category="Table Fans", brand="Acme")
    b = c.fetch("w", **ALL)
    assert [r["source_review_id"] for r in b.reviews] == ["1", "2", "3", "4", "5"]
    assert len(b.products) == 1 and b.products[0]["source_review_records"] == 5
    assert b.products[0]["product_category"] == "table_fans" and b.products[0]["brand"] == "Acme"
    for p in b.products:
        Product(**p)
    for r in b.reviews:
        Review(**r)
    assert all(str(q.url).startswith("https://api.judge.me/api/v1/reviews?") for q in server.requests)
    assert not any(TOKEN in str(q.url) for q in server.requests)


def test_a_review_repeated_across_pages_is_kept_once_and_a_repeating_server_ends():
    rows = [review(1), review(2), review(2), review(3)]
    b = connector(FakeJudgeMe(rows))[0].fetch("w", **ALL)
    assert [r["source_review_id"] for r in b.reviews] == ["1", "2", "3"]

    same_page = lambda request: httpx.Response(200, json={"reviews": [review(1)]})  # noqa: E731
    c = JudgeMeConnector(SHOP, TOKEN, client=httpx.Client(transport=httpx.MockTransport(same_page)))
    assert len(c.fetch("w", **ALL).reviews) == 1


def test_no_personal_data_is_kept():
    b = connector(FakeJudgeMe([review(1)]))[0].fetch("w", **ALL)
    stored = json.dumps([b.products, b.reviews, b.notes], default=str)
    for private in ("example.com", "Asha", "15550100", "203.0.113.9", TOKEN):
        assert private not in stored
    r = b.reviews[0]
    assert r["reviewer_hash"] and r["source_payload"]["curated"] == "ok" and r["source_payload"]["product_handle"] == "acme-fan"


def test_unusable_reviews_are_listed_and_unpublished_ones_are_kept():
    rows = [
        review(1, product_external_id=None, product_title=None),
        review(2, body="  "),
        review(3, rating=0),
        review(4, created_at=None),
        review(5, curated="spam", hidden=True),
        review(6, created_at="2025-12-31T23:59:59+00:00"),
        review(7, verified_buyer=None, verified="unconfirmed-buyer"),
        review(8, verified_buyer=None, verified="confirmed-buyer"),
    ]
    b = connector(FakeJudgeMe(rows))[0].fetch("w", since=date(2026, 1, 1), until=date(2026, 3, 5), import_batch_id="b")
    assert {r["review"]: r["reason"] for r in b.notes["rejected"]} == {
        "1": "review of the store, not of a product", "2": "empty review text",
        "3": "rating must be a number from 1 to 5", "4": "missing or unreadable review date",
    }
    assert {r["source_review_id"]: r["verified_purchase"] for r in b.reviews} == {"5": True, "7": False, "8": True}
    assert b.notes["received"] == 8 and b.notes["outside_dates"] == 1 and b.notes["not_published"] == 1


def test_temporary_failures_are_retried_and_lasting_ones_import_nothing():
    server = FakeJudgeMe([review(1)], failures=[httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(503),
                                                httpx.ConnectTimeout("slow")])
    c, waits = connector(server)
    assert len(c.fetch("w", **ALL).reviews) == 1 and waits == [7.0, 2.0, 4.0]

    c, waits = connector(FakeJudgeMe([], failures=[httpx.Response(500)] * 9))
    with pytest.raises(JudgeMeError, match="HTTP 500 on page 1; gave up after 4 attempts"):
        c.fetch("w", **ALL)
    assert len(waits) == 3

    for odd in (httpx.Response(200, text="<html>"), httpx.Response(200, json={"error": "x"}), httpx.Response(200, json=[1])):
        with pytest.raises(JudgeMeError, match="unexpected response"):
            connector(FakeJudgeMe([], failures=[odd]))[0].fetch("w", **ALL)


def test_bad_credentials_and_store_size_limit(monkeypatch):
    with pytest.raises(JudgeMeInputError, match="private token") as exc:
        connector(FakeJudgeMe([review(1)]), token="wrong-token")[0].fetch("w", **ALL)
    assert "wrong-token" not in str(exc.value)
    assert normalise_shop_domain(" https://Acme.myshopify.com/admin ") == SHOP
    for bad in ("", "acme", "a b.com", "acme.com?x=1", "-.com"):
        with pytest.raises(JudgeMeInputError):
            normalise_shop_domain(bad)
    for bad in ("  ", "tok\nen", "tokén"):
        with pytest.raises(JudgeMeInputError):
            JudgeMeConnector(SHOP, bad)
    monkeypatch.setattr(judgeme, "MAX_REVIEWS", 3)
    with pytest.raises(JudgeMeError, match="more than 3 reviews"):
        connector(FakeJudgeMe([review(i) for i in range(5)]))[0].fetch("w", **ALL)


def test_sync_endpoint_loads_tags_and_is_idempotent(client, monkeypatch, db_engine):  # noqa: F811
    server = FakeJudgeMe([review(1), review(2, body="Works fine.", rating=5, curated="spam"), review(3, body="")])
    monkeypatch.setattr(judgeme, "_http_client", server.http)
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    url, body = f"/workspaces/{ws}/connectors/judgeme/sync", {"shop_domain": SHOP, "api_token": TOKEN, "category": "Fans"}

    first = client.post(url, json=body)
    assert first.status_code == 200, first.text
    out = first.json()
    assert (out["inserted"], out["rejected_count"], out["not_published"], out["products"]) == (2, 1, 1, 1)
    assert out["embedded"] == 2 and out["topic_mentions"] >= 1 and TOKEN not in first.text

    server.reviews.append(review(4))
    again = client.post(url, json=body).json()
    assert (again["inserted"], again["skipped_existing"]) == (1, 2)
    with session_scope(db_engine) as s:
        batches = s.scalars(select(ImportBatch).where(ImportBatch.workspace_id == ws).order_by(ImportBatch.started_at)).all()
        assert [(b.status, b.rows_inserted, b.rows_skipped_existing) for b in batches] == [("completed", 2, 0), ("completed", 1, 2)]
        assert batches[0].dataset_id == SHOP and batches[0].summary["not_published"] == 1
    products = client.get(f"/workspaces/{ws}/products").json()
    assert [(p["product_name"], p["product_category"]) for p in products] == [("Acme Fan", "fans")]

    wrong = client.post(url, json=body | {"api_token": "nope"})
    assert wrong.status_code == 422 and "nope" not in wrong.text
    assert client.post(url, json=body | {"shop_domain": "acme"}).status_code == 422
    assert client.post(url, json=body | {"since": "2026-02-01", "until": "2026-01-01"}).status_code == 422
    server.failures = [httpx.Response(404)]
    assert client.post(url, json=body).status_code == 502
