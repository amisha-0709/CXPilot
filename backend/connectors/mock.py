"""Mock review connector: deterministic synthetic reviews with planted, known defects.

This is a clearly labelled stand-in for a live connector (source = "mock",
product names end in "(mock)"). Because the defects are planted, it doubles as
a ground-truth scenario for the alert and Launch Pulse statistics:

1. Nimbus Buds Pro: charging complaints rise from ~4% to ~22% of reviews
   from ``defect_start`` onward (an emerging issue an alert should catch).
2. Nimbus Buds X2: launches at ``launch_date`` with ~25% connectivity
   complaints in its first months, versus ~5% for its peers at the same age
   (a launch problem Launch Pulse should flag).

All other topic rates are the same for every product, so anything else that
fires is a false positive.
"""

from __future__ import annotations

import hashlib
import random
from datetime import date, datetime, timedelta, timezone

from backend.connectors.base import ConnectorBatch
from backend.ingestion.language_detection import detect_languages
from backend.ingestion.text_cleaning import clean_text, word_count

SOURCE = "mock"
CATEGORY = "mock_earbuds"

COMPLAINTS = {
    "charging": [
        "The case stopped charging the earbuds after a few weeks.",
        "One earbud will not charge anymore, the contacts seem faulty.",
        "Charging is unreliable, sometimes the case just does not charge at all.",
        "It takes forever to charge and the case light keeps blinking.",
    ],
    "connectivity": [
        "Bluetooth keeps disconnecting from my phone every few minutes.",
        "The left earbud constantly loses connection.",
        "Pairing is a nightmare, it drops the connection all the time.",
        "The audio cuts out because the connection is unstable.",
    ],
    "battery": [
        "Battery life is much shorter than advertised, about two hours.",
        "The battery drains quickly even when I am not using them.",
    ],
    "comfort_fit": [
        "They hurt my ears after an hour of wearing them.",
        "They keep falling out when I go running.",
    ],
    "sound_quality": [
        "The sound is tinny and there is almost no bass.",
        "People say my voice sounds muffled on calls.",
    ],
}
PRAISE = [
    "Sound quality is great for the price.",
    "They are comfortable and stay in place.",
    "Easy to pair with my phone.",
    "The case is small and fits in my pocket.",
    "Battery easily lasts my whole workday.",
    "Good value, I would buy them again.",
    "Noise isolation is better than I expected.",
    "I use them every day at the gym.",
]
BASE_RATES = {"charging": 0.04, "connectivity": 0.05, "battery": 0.06, "comfort_fit": 0.05, "sound_quality": 0.05}

PRODUCTS = [
    # key, name, launch offset (days from start), daily reviews
    ("nimbus-pro", "Nimbus Buds Pro (mock)", 0, 1.3),
    ("aero-lite", "Aero Lite Earbuds (mock)", 30, 1.1),
    ("pulse-mini", "Pulse Mini Earbuds (mock)", 120, 1.0),
    ("orbit-sport", "Orbit Sport Earbuds (mock)", 240, 1.0),
    ("nimbus-x2", "Nimbus Buds X2 (mock)", None, 1.4),  # launches at launch_date
]


def _digest(value: str, n: int) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:n]


class MockConnector:
    name = "mock"

    def __init__(
        self,
        *,
        seed: int = 42,
        start: date = date(2024, 1, 1),
        defect_start: date = date(2025, 3, 1),
        defect_rate: float = 0.22,
        launch_date: date = date(2025, 1, 6),
        launch_connectivity_rate: float = 0.25,
        launch_defect_days: int = 120,
    ) -> None:
        self.seed, self.start = seed, start
        self.defect_start, self.defect_rate = defect_start, defect_rate
        self.launch_date, self.launch_connectivity_rate = launch_date, launch_connectivity_rate
        self.launch_defect_days = launch_defect_days

    def launch_of(self, key: str, offset: int | None) -> date:
        return self.launch_date if offset is None else self.start + timedelta(days=offset)

    def rates(self, key: str, day: date) -> dict[str, float]:
        r = dict(BASE_RATES)
        if key == "nimbus-pro" and day >= self.defect_start:
            r["charging"] = self.defect_rate
        if key == "nimbus-x2" and day < self.launch_date + timedelta(days=self.launch_defect_days):
            r["connectivity"] = self.launch_connectivity_rate
        return r

    def fetch(self, workspace_id: str, *, since: date, until: date, import_batch_id: str) -> ConnectorBatch:
        now = datetime.now(timezone.utc)
        batch = ConnectorBatch(SOURCE, notes={"planted": self.planted()})
        pending = []
        for key, name, offset, per_day in PRODUCTS:
            launch = self.launch_of(key, offset)
            pid = f"mock-p-{key}"
            batch.products.append({
                "product_id": pid, "source": SOURCE, "source_product_id": key, "product_name": name, "brand": "MockAudio",
                "product_category": CATEGORY, "source_category_path": ["Mock", "Earbuds"], "product_model": key,
                "first_available_date": launch, "source_average_rating": None, "source_rating_count": None,
                "source_review_records": None, "workspace_id": workspace_id,
            })
            day = max(since, launch)
            while day < until:
                # Each (product, day) has its own RNG, so any date range yields the same reviews.
                rng = random.Random(f"{self.seed}|{key}|{day.isoformat()}")
                n = int(per_day) + (rng.random() < per_day - int(per_day))
                for i in range(n):
                    rates = self.rates(key, day)
                    issues = [t for t, p in rates.items() if rng.random() < p]
                    sentences = [rng.choice(COMPLAINTS[t]) for t in issues]
                    sentences += rng.sample(PRAISE, k=max(0, rng.randint(1, 3) - len(issues)))
                    rng.shuffle(sentences)
                    text = " ".join(sentences)
                    rating = float(rng.choice([1, 2, 2, 3]) if issues else rng.choice([4, 5, 5, 5]))
                    ts = datetime.combine(day, datetime.min.time(), timezone.utc) + timedelta(minutes=rng.randint(0, 1439))
                    source_id = f"{key}|{day.isoformat()}|{i}"
                    clean = clean_text(text)
                    pending.append({
                        "review_id": f"mock-r-{_digest(f'{workspace_id}|{source_id}', 20)}", "source_review_id": source_id,
                        "review_text": text, "review_text_clean": clean, "review_title": None, "rating": rating,
                        "review_date": ts, "product_id": pid, "product_name": name, "brand": "MockAudio",
                        "product_category": CATEGORY, "product_model": key, "product_version": None, "country": None,
                        "language": "und", "language_confidence": None, "source": SOURCE, "verified_purchase": None,
                        "helpful_votes": None, "source_url": None, "reviewer_hash": None, "word_count": word_count(clean),
                        "quality_flags": [], "imported_at": now, "import_batch_id": import_batch_id,
                        "workspace_id": workspace_id, "source_payload": {"mock": True, "planted_topics": issues},
                    })
                day += timedelta(days=1)
        for r, lang in zip(pending, detect_languages([r["review_text_clean"] for r in pending]) if pending else []):
            r["language"], r["language_confidence"] = lang.language, lang.confidence
        batch.reviews = pending
        return batch

    def planted(self) -> list[dict]:
        return [
            {"kind": "emerging_issue", "product_id": "mock-p-nimbus-pro", "topic": "charging",
             "from": self.defect_start.isoformat(), "rate_before": BASE_RATES["charging"], "rate_after": self.defect_rate},
            {"kind": "launch_issue", "product_id": "mock-p-nimbus-x2", "topic": "connectivity",
             "launch": self.launch_date.isoformat(), "rate": self.launch_connectivity_rate,
             "peer_rate": BASE_RATES["connectivity"], "days": self.launch_defect_days},
        ]
