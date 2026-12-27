"""Judge.me connector: a store's own reviews, read with the store's private API token.

API reference: https://judge.me/api/docs (``GET /api/v1/reviews``). What shapes this code:

- The endpoint has no date filter and does not document its order, so every page
  is read and ``since`` / ``until`` are applied here.
- The page-size limit is not in the API spec (the help centre says 100), so paging
  ends at an empty page, never at a "short" one.
- Each record carries the reviewer's email, phone, name and IP address. None of
  that is stored: the reviewer becomes a hash and ``source_payload`` only keeps
  the fields listed in ``PAYLOAD_FIELDS``.
- Reviews the store has not published are imported too, because they are customer
  feedback like any other. ``source_payload.curated`` says which they are.
"""

from __future__ import annotations

import re
import time
from datetime import date, datetime, timezone
from typing import Callable, Iterator

import httpx

from backend.connectors.base import ConnectorBatch
from backend.ingestion.csv_import import _digest, _parse_date, _parse_rating, _slug
from backend.ingestion.datasets.amazon_reviews_2023 import quality_flags
from backend.ingestion.language_detection import detect_languages
from backend.ingestion.text_cleaning import clean_text, normalise_for_dedup, word_count

SOURCE = "judgeme"
BASE_URL = "https://api.judge.me/api/v1"
PER_PAGE = 100
MAX_REVIEWS = 50_000  # same limit as a CSV upload
MAX_ATTEMPTS = 4
MAX_WAIT_SECONDS = 60.0

VERIFIED = {"confirmed-buyer", "buyer", "verified-purchase", "semi-verified-purchase", "admin"}
PAYLOAD_FIELDS = (
    "source", "curated", "hidden", "verified", "imported", "pinned", "product_handle",
    "has_published_pictures", "has_published_videos", "updated_at",
)
_DOMAIN = re.compile(r"(?=.{4,100}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


class JudgeMeError(RuntimeError):
    """The import cannot go ahead. Messages never contain the API token."""


class JudgeMeInputError(JudgeMeError, ValueError):
    """The shop domain or token is unusable or was refused."""


def normalise_shop_domain(value: str) -> str:
    domain = re.sub(r"^https?://", "", value.strip().lower()).split("/")[0]
    if not _DOMAIN.fullmatch(domain):
        raise JudgeMeInputError("shop domain must look like your-store.myshopify.com")
    return domain


def _http_client() -> httpx.Client:
    return httpx.Client(timeout=30)


class JudgeMeConnector:
    name = SOURCE

    def __init__(
        self,
        shop_domain: str,
        api_token: str,
        *,
        category: str | None = None,
        brand: str | None = None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.shop_domain = normalise_shop_domain(shop_domain)
        token = api_token.strip()
        if not token or not token.isascii() or not token.isprintable():
            raise JudgeMeInputError("enter the private API token from Judge.me (Settings > Integrations)")
        self._token = token
        self.category = _slug(category or "uncategorised")
        self.brand = (brand or "").strip() or None
        self._client = client
        self._sleep = sleep

    # -------------------------------------------------------------- HTTP

    def _get_page(self, client: httpx.Client, page: int) -> list[dict]:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            wait = float(2 ** (attempt - 1))
            try:
                r = client.get(
                    f"{BASE_URL}/reviews",
                    params={"shop_domain": self.shop_domain, "page": page, "per_page": PER_PAGE},
                    headers={"X-Api-Token": self._token},  # a header, so the token stays out of URLs and logs
                )
            except httpx.TransportError as exc:
                problem = f"could not reach Judge.me ({type(exc).__name__})"
            else:
                if r.status_code == 200:
                    return self._reviews_in(r, page)
                if r.status_code in (401, 403):
                    raise JudgeMeInputError(
                        "Judge.me refused the shop domain or API token. Use the private token, not the public one"
                    )
                problem = f"Judge.me answered HTTP {r.status_code} on page {page}"
                if r.status_code != 429 and r.status_code < 500:
                    raise JudgeMeError(problem)
                retry_after = r.headers.get("retry-after", "")
                if retry_after.isdigit():
                    wait = min(float(retry_after), MAX_WAIT_SECONDS)
            if attempt < MAX_ATTEMPTS:
                self._sleep(wait)
        raise JudgeMeError(f"{problem}; gave up after {MAX_ATTEMPTS} attempts, nothing was imported")

    @staticmethod
    def _reviews_in(r: httpx.Response, page: int) -> list[dict]:
        try:
            reviews = r.json()["reviews"]
        except (ValueError, KeyError, TypeError):
            reviews = None
        if not isinstance(reviews, list) or not all(isinstance(x, dict) and x.get("id") is not None for x in reviews):
            raise JudgeMeError(f"Judge.me sent an unexpected response on page {page}, nothing was imported")
        return reviews

    def _all_reviews(self, client: httpx.Client) -> Iterator[dict]:
        """Every review once. A review posted while we read moves others to the next page, so ids can repeat."""
        seen: set[str] = set()
        page = 1
        while True:
            new = [r for r in self._get_page(client, page) if str(r["id"]) not in seen]
            if not new:  # past the last page (or the server is repeating itself)
                return
            for r in new:
                if str(r["id"]) not in seen:
                    seen.add(str(r["id"]))
                    yield r
            if len(seen) > MAX_REVIEWS:
                raise JudgeMeError(f"the store has more than {MAX_REVIEWS:,} reviews, the limit per import")
            page += 1

    # -------------------------------------------------------------- mapping

    def fetch(self, workspace_id: str, *, since: date, until: date, import_batch_id: str) -> ConnectorBatch:
        """Reviews created from ``since`` to ``until`` (UTC days, both included).

        Unusable reviews are listed in ``notes["rejected"]`` with a reason."""
        client = self._client or _http_client()
        try:
            raw = list(self._all_reviews(client))
        finally:
            if self._client is None:
                client.close()

        now = datetime.now(timezone.utc)
        products: dict[str, dict] = {}
        rejected: list[dict] = []
        pending: list[tuple[dict, bool]] = []
        seen_text: set[tuple[str, str]] = set()
        outside = 0

        for r in raw:
            def reject(reason: str) -> None:
                rejected.append({"review": str(r["id"]), "reason": reason})

            when = _parse_date(r.get("created_at"))
            if when is None:
                reject("missing or unreadable review date")
                continue
            if not since <= when.date() <= until:
                outside += 1
                continue
            external_id = r.get("product_external_id")
            if not external_id:
                reject("review of the store, not of a product")
                continue
            text = r.get("body")
            if not isinstance(text, str) or not text.strip():
                reject("empty review text")
                continue
            rating = _parse_rating(r.get("rating"))
            if rating == "invalid":
                reject("rating must be a number from 1 to 5")
                continue

            title = str(r.get("product_title") or "").strip() or None
            product_id = f"jm-p-{_digest(f'{workspace_id}|{self.shop_domain}|{external_id}', 16)}"
            product = products.setdefault(product_id, {
                "product_id": product_id, "source": SOURCE, "source_product_id": str(external_id),
                "product_name": title, "brand": self.brand, "product_category": self.category,
                "source_category_path": [], "product_model": None, "first_available_date": None,
                "source_average_rating": None, "source_rating_count": None, "source_review_records": 0,
                "workspace_id": workspace_id,
            })
            product["source_review_records"] += 1
            product["product_name"] = product["product_name"] or title

            reviewer = r.get("reviewer") if isinstance(r.get("reviewer"), dict) else {}
            reviewer_hash = _digest(f"{self.shop_domain}|{reviewer['id']}", 16) if reviewer.get("id") else None
            clean = clean_text(text)
            key = (reviewer_hash or "", normalise_for_dedup(clean))
            duplicate = bool(reviewer_hash and key[1]) and key in seen_text
            seen_text.add(key)

            verified = r.get("verified_buyer")
            if not isinstance(verified, bool):
                verified = r["verified"] in VERIFIED if r.get("verified") else None
            pending.append(({
                "review_id": f"jm-r-{_digest(f'{workspace_id}|{self.shop_domain}|' + str(r['id']), 20)}",
                "source_review_id": str(r["id"]), "review_text": text, "review_text_clean": clean,
                "review_title": str(r.get("title") or "").strip() or None, "rating": rating, "review_date": when,
                "product_id": product_id, "product_name": title, "brand": self.brand,
                "product_category": self.category, "product_model": None, "product_version": None, "country": None,
                "language": "und", "language_confidence": None, "source": SOURCE, "verified_purchase": verified,
                "helpful_votes": None, "source_url": None, "reviewer_hash": reviewer_hash,
                "word_count": word_count(clean), "quality_flags": [], "imported_at": now,
                "import_batch_id": import_batch_id, "workspace_id": workspace_id,
                "source_payload": {k: r[k] for k in PAYLOAD_FIELDS if r.get(k) is not None},
            }, duplicate))

        reviews = []
        languages = detect_languages([r["review_text_clean"] for r, _ in pending]) if pending else []
        for (review, duplicate), lang in zip(pending, languages):
            review["language"], review["language_confidence"] = lang.language, lang.confidence
            review["quality_flags"] = quality_flags(
                text_clean=review["review_text_clean"], word_count=review["word_count"],
                language=lang.language, duplicate=duplicate,
            )
            reviews.append(review)
        return ConnectorBatch(source=SOURCE, products=list(products.values()), reviews=reviews, notes={
            "received": len(raw),
            "outside_dates": outside,
            "rejected": rejected,
            "not_published": sum(r["source_payload"].get("curated") == "spam" for r in reviews),
            "non_english": sum(r["language"] != "en" for r in reviews),
        })
