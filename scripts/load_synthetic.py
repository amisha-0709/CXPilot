#!/usr/bin/env python3
"""Load the invented sample data and run the analysis, so a new setup has something to show.

    python scripts/load_synthetic.py                     # fills the "mock" workspace, about a minute on a CPU
    python scripts/load_synthetic.py --write-csv FILE    # only writes the small CSV used to try the import page

Five invented earbuds and 2,621 invented reviews with two planted problems (see
backend/connectors/mock.py). No AI key is needed. Running it twice adds nothing.
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.connectors.mock import MockConnector  # noqa: E402

SINCE, UNTIL = date(2024, 1, 1), date(2025, 9, 1)
# Same id as POST /connectors/mock/sync, so the two are interchangeable.
BATCH = f"mock-{SINCE}-{UNTIL}-42"


def write_csv(path: Path) -> None:
    """One product with the rising charging fault, in the shape of an ordinary review export."""
    b = MockConnector().fetch("sample", since=date(2024, 3, 1), until=date(2025, 6, 1), import_batch_id=BATCH)
    rows = [r for r in b.reviews if r["product_model"] == "nimbus-pro"]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "product", "category", "date", "stars", "review"])
        for r in rows:
            w.writerow([r["source_review_id"], r["product_name"], "earbuds", r["review_date"].date(), int(r["rating"]), r["review_text"]])
    print(f"{len(rows)} invented reviews written to {path}")


def load(ws: str) -> None:
    from backend.database.session import get_engine, session_scope
    from backend.intelligence.embeddings import get_embedder
    from backend.intelligence.topic_tagger import load_tagger
    from backend.services.alerts import add_months, run_alerts
    from backend.services.ingest import ingest_records
    from backend.services.launch_pulse import build_report

    tagger = load_tagger()
    b = MockConnector().fetch(ws, since=SINCE, until=UNTIL, import_batch_id=BATCH)
    res = ingest_records(get_engine(), ws, import_batch_id=BATCH, source=b.source, dataset_id="mock", products=b.products,
                         reviews=b.reviews, embedder=get_embedder(), tagger=tagger, summary={"planted": b.notes["planted"]})
    print(f"{res['inserted']} reviews added, {res['skipped_existing']} already there, {res['topic_mentions']} complaints found")

    alerts, month = 0, date(2024, 10, 1)
    while month <= UNTIL:
        with session_scope() as s:
            alerts += len(run_alerts(s, ws, month, tagger_version=tagger.version).alerts)
        month = add_months(month, 1)
    with session_scope() as s:
        status = build_report(s, ws, "mock-p-nimbus-x2", tagger_version=tagger.version).status
    print(f'{alerts} alerts; launch report: {status}. Open the web app and choose the "{ws}" workspace.')


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default="mock")
    ap.add_argument("--write-csv", type=Path, metavar="FILE")
    a = ap.parse_args()
    write_csv(a.write_csv) if a.write_csv else load(a.workspace)
