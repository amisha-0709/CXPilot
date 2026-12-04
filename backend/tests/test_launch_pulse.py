"""Launch Pulse: age-matched peer comparison, report states, investigation hand-off."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from backend.database.models import LaunchReport
from backend.database.session import session_scope
from backend.intelligence.embeddings import HashingEmbedder
from backend.services import review_store
from backend.services.launch_pulse import (
    NEGATIVE,
    PulseRules,
    build_report,
    investigation_request,
    investigation_signal,
    launch_candidates,
    launch_dates,
)
from backend.services.topics import tag_workspace
from backend.tests.test_review_store import product, review
from backend.tests.test_topics_alerts import loud_tagger

RULES = PulseRules(days=90, min_launch_reviews=30, min_peer_reviews=30, min_peers=3)


def _p(pid: str, ws: str, launch: date | None, category: str = "laptops") -> dict:
    p = product(pid, ws=ws, category=category)
    p["first_available_date"] = launch
    return p


def _reviews(ws, pid, start: date, n: int, loud: int, category="laptops", rating=4.0, offset=0) -> list[dict]:
    out = []
    for i in range(n):
        r = review(f"{pid}-r{offset + i}", pid, "it is loud and annoying" if i < loud else "works fine and looks nice", rating=rating, ws=ws)
        r["review_date"] = datetime.combine(start + timedelta(days=i % 80), datetime.min.time(), timezone.utc)
        r["product_category"] = category
        out.append(r)
    return out


@pytest.fixture(scope="module")
def launches(db_engine):
    """laptops: peers p2-p4 launched 2021 with ~5% 'loud'; p1 launched 2022 with 50% 'loud'.
    p5 launched with only 10 reviews. tablets: t1 with one peer only (no baseline).
    p6 has a listing date contradicted by reviews a year earlier."""
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    products = [_p(f"p{i}", ws, date(2021, i, 1)) for i in (2, 3, 4)]
    products += [_p("p1", ws, date(2022, 1, 1)), _p("p5", ws, date(2022, 2, 1)), _p("p6", ws, date(2022, 6, 1))]
    products += [_p("t1", ws, date(2022, 1, 1), "tablets"), _p("t2", ws, date(2021, 1, 1), "tablets")]
    rows = []
    for i in (2, 3, 4):
        rows += _reviews(ws, f"p{i}", date(2021, i, 1), 40, 2)
        rows += _reviews(ws, f"p{i}", date(2021, i, 1) + timedelta(days=200), 40, 30, offset=100)  # late: outside window
    rows += _reviews(ws, "p1", date(2022, 1, 1), 40, 20, rating=2.0)
    rows += _reviews(ws, "p5", date(2022, 2, 1), 10, 5)
    rows += _reviews(ws, "p6", date(2021, 6, 1), 40, 0)
    rows += _reviews(ws, "t1", date(2022, 1, 1), 40, 5, category="tablets")
    rows += _reviews(ws, "t2", date(2021, 1, 1), 40, 5, category="tablets")
    with session_scope(db_engine) as s:
        review_store.load_batch(s, workspace_id=ws, import_batch_id="b1", source="test", dataset_id=None, products=products, reviews=rows)
        review_store.embed_missing(s, ws, HashingEmbedder())
    tag_workspace(db_engine, ws, loud_tagger())
    return ws


def test_launch_date_falls_back_to_first_review_when_listing_is_contradicted(db_engine, launches):
    with session_scope(db_engine) as s:
        dates = launch_dates(s, launches)
    assert dates["p1"] == (date(2022, 1, 1), "listing", "laptops")
    assert dates["p6"] == (date(2021, 6, 1), "first_review", "laptops")


def test_report_flags_worse_topic_against_age_matched_peers(db_engine, launches):
    with session_scope(db_engine) as s:
        r = build_report(s, launches, "p1", rules=RULES)
        assert r.status == "ok"
        # p5: too few reviews. p6 counts from its first review (2021-06), so its window is complete.
        assert sorted(r.peer_product_ids) == ["p2", "p3", "p4", "p6"]
        noise = next(m for m in r.metrics if m["key"] == "noise")
        # peers measured over their own first 90 days only: the late 'loud' reviews are excluded
        assert (noise["peers"]["count"], noise["peers"]["reviews"]) == (6, 160)
        assert (noise["launch"]["count"], noise["launch"]["reviews"]) == (20, 40)
        assert noise["verdict"] == "worse_than_normal" and noise["evidence_review_ids"]
        neg = next(m for m in r.metrics if m["key"] == NEGATIVE)
        assert neg["launch"]["count"] == 40 and neg["verdict"] == "worse_than_normal"
        assert r.summary["worse_than_normal"] == [NEGATIVE, "noise"]
        assert all(m["verdict"] == "in_line" for m in r.metrics if m["key"] not in (NEGATIVE, "noise"))

        question, scope = investigation_request(r, "noise")
        signal = investigation_signal(r, "noise")
    assert (signal["launch_reviews_mentioning_topic"], signal["launch_reviews"]) == (20, 40)
    assert (signal["peer_reviews_mentioning_topic"], signal["peer_reviews"]) == (6, 160)
    assert signal["verdict"] == "worse_than_normal" and signal["launch_share"] == 0.5
    assert "first 90 days" in question and "noise" in question.lower()
    assert scope.product_ids == ["p1"] and scope.date_from == date(2022, 1, 1) and scope.date_to == date(2022, 4, 1)


def test_report_states_insufficient_and_no_baseline(db_engine, launches):
    with session_scope(db_engine) as s:
        small = build_report(s, launches, "p5", rules=RULES)
        assert small.status == "insufficient_data" and "peers" not in small.metrics[0]
        lonely = build_report(s, launches, "t1", rules=RULES)
        assert lonely.status == "no_baseline" and lonely.summary["peer_products"] == 1
        assert all("verdict" not in m for m in lonely.metrics)


def test_as_of_replay_cuts_the_window_and_report_is_upserted(db_engine, launches):
    with session_scope(db_engine) as s:
        early = build_report(s, launches, "p1", as_of=date(2022, 1, 31), rules=RULES)
        assert early.days_covered == 30 and early.window_end == date(2022, 1, 31)
        assert early.summary["launch_reviews"] < 40
        again = build_report(s, launches, "p1", as_of=date(2022, 1, 31), rules=RULES)
        assert again.report_id == early.report_id
        assert s.query(LaunchReport).filter_by(workspace_id=launches, product_id="p1").count() == 2  # 30-day + 90-day
        assert {c["product_id"] for c in launch_candidates(s, launches, RULES)} >= {"p1", "p5", "t1"}
