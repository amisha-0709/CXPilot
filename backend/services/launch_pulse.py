"""Product Launch Pulse: how customers reacted to a product's launch, compared with normal.

"Normal" is age-matched: the other products in the same category, each measured
over its *own* first N days after launch. A launch is therefore never compared
with mature products, whose reviewers have owned them for longer.

Report states:
- ``ok``: enough launch reviews and enough peers to compare.
- ``no_baseline``: enough launch reviews, but fewer than ``min_peers`` peers with
  enough early reviews. Launch numbers are shown, with no comparison.
- ``insufficient_data``: too few launch reviews to say anything; counts only.

Comparisons (1-3 star share and each complaint topic) use a two-sided Fisher
exact test of the launch against the pooled peers, with Benjamini-Hochberg
across all comparisons in the report. Each comparison also shows the spread of
per-peer rates, so one large peer cannot hide in the pooled number.
"""

from __future__ import annotations

import hashlib
import statistics
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from backend.database.models import LaunchReport, ProductRecord, ReviewRecord, TopicMention
from backend.intelligence.aspects import TOPIC_BY_KEY, TOPIC_KEYS
from backend.services.alerts import benjamini_hochberg

NEGATIVE = "negative_share"  # pseudo-metric key: share of 1-3 star reviews


@dataclass(frozen=True)
class PulseRules:
    days: int = 90
    min_launch_reviews: int = 30
    min_peer_reviews: int = 30
    min_peers: int = 3
    fdr: float = 0.05
    min_ratio: float = 1.5
    min_mentions: int = 5
    # first_available_date is trusted only if reviews do not start long before it
    max_reviews_before_launch_days: int = 30


def _utc(d: date) -> datetime:
    return datetime.combine(d, time.min, timezone.utc)


def launch_dates(session: Session, workspace_id: str, rules: PulseRules = PulseRules()) -> dict[str, tuple[date, str, str]]:
    """product_id -> (launch date, source, category). Source is "listing" (first_available_date)
    or "first_review" when the listing date is missing or contradicted by earlier reviews."""
    rows = session.execute(
        select(
            ProductRecord.product_id,
            ProductRecord.product_category,
            ProductRecord.first_available_date,
            func.min(ReviewRecord.review_date),
        )
        .join(ReviewRecord, and_(ReviewRecord.workspace_id == ProductRecord.workspace_id, ReviewRecord.product_id == ProductRecord.product_id))
        .where(ProductRecord.workspace_id == workspace_id, ReviewRecord.language == "en")
        .group_by(ProductRecord.product_id, ProductRecord.product_category, ProductRecord.first_available_date)
    ).all()
    out = {}
    for pid, cat, listed, first_review in rows:
        first = first_review.date()
        if listed and first >= listed - timedelta(days=rules.max_reviews_before_launch_days):
            out[pid] = (listed, "listing", cat)
        else:
            out[pid] = (first, "first_review", cat)
    return out


@dataclass
class WindowCounts:
    reviews: int
    negative: int
    rating_sum: float
    topics: dict[str, int]


def window_counts(session: Session, workspace_id: str, product_id: str, start: date, end: date) -> WindowCounts:
    conds = [
        ReviewRecord.workspace_id == workspace_id,
        ReviewRecord.product_id == product_id,
        ReviewRecord.language == "en",
        ReviewRecord.review_date >= _utc(start),
        ReviewRecord.review_date < _utc(end),
    ]
    n, neg, rsum = session.execute(
        select(func.count(), func.count().filter(ReviewRecord.rating <= 3), func.coalesce(func.sum(ReviewRecord.rating), 0)).where(*conds)
    ).one()
    mentions = (
        select(TopicMention.review_id, TopicMention.topic)
        .where(TopicMention.workspace_id == workspace_id)
        .distinct()
        .subquery()
    )
    topics = dict(
        session.execute(
            select(mentions.c.topic, func.count())
            .select_from(ReviewRecord)
            .join(mentions, mentions.c.review_id == ReviewRecord.review_id)
            .where(*conds)
            .group_by(mentions.c.topic)
        ).all()
    )
    return WindowCounts(n, neg, float(rsum), topics)


def fisher_two_sided(k1: int, n1: int, k2: int, n2: int) -> float:
    from scipy.stats import fisher_exact

    return float(fisher_exact([[k1, n1 - k1], [k2, n2 - k2]]).pvalue)


def _ratio(k1: int, n1: int, k2: int, n2: int) -> float:
    return ((k1 + 0.5) / (n1 + 1)) / ((k2 + 0.5) / (n2 + 1))


def _evidence(session: Session, workspace_id: str, product_id: str, topic: str, start: date, end: date, limit: int = 5) -> list[str]:
    rows = session.execute(
        select(TopicMention.review_id)
        .join(ReviewRecord, and_(ReviewRecord.workspace_id == TopicMention.workspace_id, ReviewRecord.review_id == TopicMention.review_id))
        .where(
            TopicMention.workspace_id == workspace_id,
            TopicMention.topic == topic,
            ReviewRecord.product_id == product_id,
            ReviewRecord.review_date >= _utc(start),
            ReviewRecord.review_date < _utc(end),
        )
        .group_by(TopicMention.review_id)
        .order_by(func.max(TopicMention.score).desc(), TopicMention.review_id)
        .limit(limit)
    ).all()
    return [r.review_id for r in rows]


def build_report(
    session: Session,
    workspace_id: str,
    product_id: str,
    *,
    as_of: date | None = None,
    rules: PulseRules = PulseRules(),
    tagger_version: str | None = None,
) -> LaunchReport:
    """Compute and store a Launch Pulse report. ``as_of`` replays the report at an earlier date
    (the window is cut there); by default the full ``rules.days`` window is used."""
    dates = launch_dates(session, workspace_id, rules)
    if product_id not in dates:
        raise KeyError(f"product {product_id} has no English reviews in workspace {workspace_id}")
    launch, source, category = dates[product_id]
    end = launch + timedelta(days=rules.days)
    if as_of and as_of < end:
        end = max(as_of, launch)
    days_covered = (end - launch).days
    product = session.get(ProductRecord, (workspace_id, product_id))

    this = window_counts(session, workspace_id, product_id, launch, end)
    data_end = session.scalar(select(func.max(ReviewRecord.review_date)).where(ReviewRecord.workspace_id == workspace_id)).date()
    peers = []
    for pid, (plaunch, _, pcat) in dates.items():
        if pid == product_id or pcat != category:
            continue
        if plaunch + timedelta(days=days_covered) > data_end + timedelta(days=1):
            continue  # peer's own window is not complete in the data
        c = window_counts(session, workspace_id, pid, plaunch, plaunch + timedelta(days=days_covered))
        if c.reviews >= rules.min_peer_reviews:
            peers.append((pid, c))

    if this.reviews < rules.min_launch_reviews:
        status = "insufficient_data"
    elif len(peers) < rules.min_peers or days_covered == 0:
        status = "no_baseline"
    else:
        status = "ok"

    def metric(key: str, k: int, peer_k: list[int]) -> dict:
        m = {
            "key": key,
            "label": "1-3 star reviews" if key == NEGATIVE else TOPIC_BY_KEY[key].label,
            "launch": {"count": k, "reviews": this.reviews, "rate": round(k / this.reviews, 4) if this.reviews else None},
        }
        if status == "ok":
            K, N = sum(peer_k), sum(c.reviews for _, c in peers)
            rates = [pk / c.reviews for pk, (_, c) in zip(peer_k, peers)]
            m["peers"] = {
                "count": K, "reviews": N, "rate": round(K / N, 4),
                "rate_min": round(min(rates), 4), "rate_median": round(statistics.median(rates), 4), "rate_max": round(max(rates), 4),
            }
            m["ratio"] = round(_ratio(k, this.reviews, K, N), 3)
            m["p_value"] = fisher_two_sided(k, this.reviews, K, N)
        return m

    metrics = [metric(NEGATIVE, this.negative, [c.negative for _, c in peers])]
    metrics += [metric(t, this.topics.get(t, 0), [c.topics.get(t, 0) for _, c in peers]) for t in TOPIC_KEYS]

    if status == "ok":
        for m, q in zip(metrics, benjamini_hochberg([m["p_value"] for m in metrics])):
            m["q_value"] = q
            significant = q <= rules.fdr and m["launch"]["count"] + m["peers"]["count"] >= rules.min_mentions
            if significant and m["ratio"] >= rules.min_ratio and m["launch"]["count"] >= rules.min_mentions:
                m["verdict"] = "worse_than_normal"
            elif significant and m["ratio"] <= 1 / rules.min_ratio:
                m["verdict"] = "better_than_normal"
            else:
                m["verdict"] = "in_line"
    for m in metrics:
        if m.get("verdict") == "worse_than_normal" and m["key"] != NEGATIVE:
            m["evidence_review_ids"] = _evidence(session, workspace_id, product_id, m["key"], launch, end)

    peer_avg = (
        round(sum(c.rating_sum for _, c in peers) / sum(c.reviews for _, c in peers), 2) if peers else None
    )
    summary = {
        "launch_reviews": this.reviews,
        "launch_average_rating": round(this.rating_sum / this.reviews, 2) if this.reviews else None,
        "peer_products": len(peers),
        "peer_reviews": sum(c.reviews for _, c in peers),
        "peer_average_rating": peer_avg if status == "ok" else None,
        "worse_than_normal": [m["key"] for m in metrics if m.get("verdict") == "worse_than_normal"],
        "better_than_normal": [m["key"] for m in metrics if m.get("verdict") == "better_than_normal"],
    }
    key = f"{workspace_id}|{product_id}|{launch}|{days_covered}|{rules.days}"
    report_id = f"LP-{hashlib.sha1(key.encode()).hexdigest()[:10]}"
    report = session.get(LaunchReport, (workspace_id, report_id)) or LaunchReport(workspace_id=workspace_id, report_id=report_id)
    report.product_id = product_id
    report.product_label = (product.product_name or product_id)[:200] if product else product_id
    report.category = category
    report.launch_date = launch
    report.launch_date_source = source
    report.window_end = end
    report.days_covered = days_covered
    report.status = status
    report.summary = summary
    report.metrics = metrics
    report.peer_product_ids = [pid for pid, _ in peers]
    report.rules = asdict(rules)
    report.tagger_version = tagger_version
    session.add(report)
    session.flush()
    return report


def launch_candidates(session: Session, workspace_id: str, rules: PulseRules = PulseRules()) -> list[dict]:
    """Products with their launch date and review count in the first ``rules.days`` days."""
    out = []
    for pid, (launch, source, cat) in launch_dates(session, workspace_id, rules).items():
        n = session.scalar(
            select(func.count()).where(
                ReviewRecord.workspace_id == workspace_id,
                ReviewRecord.product_id == pid,
                ReviewRecord.language == "en",
                ReviewRecord.review_date >= _utc(launch),
                ReviewRecord.review_date < _utc(launch + timedelta(days=rules.days)),
            )
        )
        out.append({"product_id": pid, "category": cat, "launch_date": launch, "source": source, "early_reviews": n})
    return sorted(out, key=lambda r: (r["category"], -r["early_reviews"]))


def investigation_request(report: LaunchReport, topic: str):
    """Question and fixed scope for investigating one topic of a launch with the LangGraph workflow."""
    from backend.agents.schemas import InvestigationScope

    t = TOPIC_BY_KEY[topic]
    question = (
        f"In the first {report.days_covered} days after launch, what are customers reporting about "
        f"'{t.label.lower()}' ({t.description.rstrip('.').lower()}) for {report.product_label}, "
        "and what might explain it?"
    )
    scope = InvestigationScope(
        product_ids=[report.product_id], date_from=report.launch_date, date_to=report.window_end, rating_focus="all"
    )
    return question, scope


def investigation_signal(report: LaunchReport, topic: str) -> dict:
    """The launch-vs-peers numbers for one topic, handed to the investigation so its answer can cite them."""
    m = next((m for m in report.metrics if m["key"] == topic), None)
    out = {
        "kind": "launch_pulse",
        "report_id": report.report_id,
        "topic": topic,
        "product": report.product_label,
        "launch_date": report.launch_date.isoformat(),
        "days_covered": report.days_covered,
        "note": "Peers are same-category products measured over their own first days. "
        "Mentions come from an automatic topic tagger and are approximate.",
    }
    if m is not None:
        out["launch_reviews"] = m["launch"]["reviews"]
        out["launch_reviews_mentioning_topic"] = m["launch"]["count"]
        out["launch_share"] = m["launch"]["rate"]
        if m.get("peers"):
            out["peer_products"] = len(report.peer_product_ids)
            out["peer_reviews"] = m["peers"]["reviews"]
            out["peer_reviews_mentioning_topic"] = m["peers"]["count"]
            out["peer_share"] = m["peers"]["rate"]
        for k in ("ratio", "q_value", "verdict"):
            if m.get(k) is not None:
                out[k] = round(m[k], 4) if isinstance(m[k], float) else m[k]
    return out
