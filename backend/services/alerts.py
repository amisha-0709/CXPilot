"""Emerging-issue alerts: complaint topics whose share of reviews rose versus a baseline.

For a run "as of" a date, every (scope, topic) pair, with scope = one product or
one category, is compared between two windows:

    baseline:  [as_of - recent_months - baseline_months, as_of - recent_months)
    recent:    [as_of - recent_months, as_of)

Test: one-sided Fisher exact test on the 2x2 table (mentioning vs not, recent vs
baseline), with Benjamini-Hochberg false-discovery control across every pair
tested in the run. A pair is only tested when both windows have enough reviews
(``min_recent_reviews`` / ``min_baseline_reviews``); otherwise it is counted as
"insufficient data", never as "no issue". An alert also needs a minimum number
of recent mentions and a minimum rate ratio, so tiny or trivial rises do not fire.

The demo data is historical, so runs take an explicit ``as_of`` (replay mode).
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timezone

from sqlalchemy import and_, case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from backend.agents.schemas import InvestigationScope
from backend.database.models import ALERT_STATUSES, Alert, ProductRecord, ReviewRecord, TopicMention
from backend.intelligence.aspects import TOPIC_BY_KEY

TEST_NAME = "one-sided Fisher exact, Benjamini-Hochberg across run"


@dataclass(frozen=True)
class AlertRules:
    recent_months: int = 3
    baseline_months: int = 12
    min_recent_reviews: int = 60
    min_baseline_reviews: int = 120
    min_recent_mentions: int = 8
    min_rate_ratio: float = 1.5
    fdr: float = 0.05
    scope_types: tuple[str, ...] = ("product", "category")


@dataclass
class PairCounts:
    scope_type: str
    scope_id: str
    topic: str
    recent_reviews: int
    recent_mentions: int
    baseline_reviews: int
    baseline_mentions: int
    p_value: float = 1.0
    q_value: float = 1.0

    @property
    def recent_rate(self) -> float:
        return self.recent_mentions / self.recent_reviews if self.recent_reviews else 0.0

    @property
    def baseline_rate(self) -> float:
        return self.baseline_mentions / self.baseline_reviews if self.baseline_reviews else 0.0

    @property
    def rate_ratio(self) -> float:
        # +0.5 smoothing keeps the ratio finite when the baseline has no mentions.
        r = (self.recent_mentions + 0.5) / (self.recent_reviews + 1)
        b = (self.baseline_mentions + 0.5) / (self.baseline_reviews + 1)
        return r / b


@dataclass
class RunSummary:
    as_of: date
    recent_from: date
    baseline_from: date
    pairs_tested: int = 0
    pairs_insufficient_data: int = 0
    alerts: list[Alert] = field(default_factory=list)
    # significant again within an open episode (see run_alerts): not a new alert
    continuing: list[tuple[str, str, str]] = field(default_factory=list)
    rules: dict = field(default_factory=dict)


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.year * 12 + (d.month - 1) + months, 12)
    return date(y, m + 1, 1)


def benjamini_hochberg(p_values: list[float]) -> list[float]:
    """BH-adjusted q-values, in the input order."""
    n = len(p_values)
    order = sorted(range(n), key=lambda i: p_values[i])
    q = [0.0] * n
    running = 1.0
    for rank in range(n, 0, -1):
        i = order[rank - 1]
        running = min(running, p_values[i] * n / rank)
        q[i] = running
    return q


def fisher_greater(recent_k: int, recent_n: int, base_k: int, base_n: int) -> float:
    from scipy.stats import fisher_exact

    table = [[recent_k, recent_n - recent_k], [base_k, base_n - base_k]]
    return float(fisher_exact(table, alternative="greater").pvalue)


def _utc(d: date) -> datetime:
    return datetime.combine(d, time.min, timezone.utc)


def window_counts(session: Session, workspace_id: str, as_of: date, rules: AlertRules) -> list[PairCounts]:
    """Review and mention counts per (scope, topic) in the recent and baseline windows."""
    recent_from = add_months(as_of, -rules.recent_months)
    baseline_from = add_months(recent_from, -rules.baseline_months)
    in_window = and_(
        ReviewRecord.workspace_id == workspace_id,
        ReviewRecord.language == "en",
        ReviewRecord.review_date >= _utc(baseline_from),
        ReviewRecord.review_date < _utc(as_of),
    )
    is_recent = case((ReviewRecord.review_date >= _utc(recent_from), True), else_=False).label("recent")
    scope_cols = {"product": ReviewRecord.product_id, "category": ReviewRecord.product_category}
    mentions = (
        select(TopicMention.review_id, TopicMention.topic)
        .where(TopicMention.workspace_id == workspace_id)
        .distinct()
        .subquery()
    )
    out: list[PairCounts] = []
    for scope_type in rules.scope_types:
        col = scope_cols[scope_type]
        totals = {
            (sid, recent): n
            for sid, recent, n in session.execute(
                select(col, is_recent, func.count()).where(in_window).group_by(col, is_recent)
            )
        }
        hits = defaultdict(int)
        for sid, recent, topic, n in session.execute(
            select(col, is_recent, mentions.c.topic, func.count())
            .select_from(ReviewRecord)
            .join(mentions, mentions.c.review_id == ReviewRecord.review_id)
            .where(in_window)
            .group_by(col, is_recent, mentions.c.topic)
        ):
            hits[(sid, topic, recent)] = n
        for sid in {sid for sid, _ in totals}:
            for topic in TOPIC_BY_KEY:
                out.append(
                    PairCounts(
                        scope_type,
                        sid,
                        topic,
                        recent_reviews=totals.get((sid, True), 0),
                        recent_mentions=hits[(sid, topic, True)],
                        baseline_reviews=totals.get((sid, False), 0),
                        baseline_mentions=hits[(sid, topic, False)],
                    )
                )
    return out


def evaluate_pairs(pairs: list[PairCounts], rules: AlertRules) -> tuple[list[PairCounts], list[PairCounts], int]:
    """Test eligible pairs; returns (tested, alerting, insufficient)."""
    tested = [
        p
        for p in pairs
        if p.recent_reviews >= rules.min_recent_reviews and p.baseline_reviews >= rules.min_baseline_reviews
    ]
    insufficient = len({(p.scope_type, p.scope_id) for p in pairs} - {(p.scope_type, p.scope_id) for p in tested})
    for p in tested:
        p.p_value = fisher_greater(p.recent_mentions, p.recent_reviews, p.baseline_mentions, p.baseline_reviews)
    for p, q in zip(tested, benjamini_hochberg([p.p_value for p in tested])):
        p.q_value = q
    alerting = [
        p
        for p in tested
        if p.q_value <= rules.fdr
        and p.recent_mentions >= rules.min_recent_mentions
        and p.rate_ratio >= rules.min_rate_ratio
    ]
    return tested, alerting, insufficient


def _alert_id(workspace_id: str, as_of: date, p: PairCounts) -> str:
    key = f"{workspace_id}|{as_of}|{p.scope_type}|{p.scope_id}|{p.topic}"
    return f"ALR-{as_of:%Y%m}-{hashlib.sha1(key.encode()).hexdigest()[:8]}"


def _evidence(session: Session, workspace_id: str, p: PairCounts, recent_from: date, as_of: date, limit: int = 8) -> list[str]:
    """Highest-scoring recent reviews in the scope that mention the topic."""
    scope_col = ReviewRecord.product_id if p.scope_type == "product" else ReviewRecord.product_category
    rows = session.execute(
        select(TopicMention.review_id, func.max(TopicMention.score).label("s"))
        .join(ReviewRecord, and_(ReviewRecord.workspace_id == TopicMention.workspace_id, ReviewRecord.review_id == TopicMention.review_id))
        .where(
            TopicMention.workspace_id == workspace_id,
            TopicMention.topic == p.topic,
            scope_col == p.scope_id,
            ReviewRecord.review_date >= _utc(recent_from),
            ReviewRecord.review_date < _utc(as_of),
        )
        .group_by(TopicMention.review_id)
        .order_by(func.max(TopicMention.score).desc(), TopicMention.review_id)
        .limit(limit)
    ).all()
    return [r.review_id for r in rows]


def _scope_labels(session: Session, workspace_id: str) -> dict[tuple[str, str], str]:
    labels = {}
    for pid, name, cat in session.execute(
        select(ProductRecord.product_id, ProductRecord.product_name, ProductRecord.product_category).where(
            ProductRecord.workspace_id == workspace_id
        )
    ):
        labels[("product", pid)] = (name or pid)[:120]
        labels[("category", cat)] = cat.replace("_", " ")
    return labels


def run_alerts(
    session: Session, workspace_id: str, as_of: date, *, tagger_version: str, rules: AlertRules = AlertRules()
) -> RunSummary:
    """Detect and store alerts for one as-of date. Re-running the same date keeps existing
    alerts (and their status) unchanged.

    One alert per episode: an issue that was last significant (when alerted, or
    in a later run as continuing) within the previous ``recent_months`` months
    is reported as continuing, and extends that alert's ``last_significant_as_of``.
    An issue that stays elevated for a year is one alert, not one every few months."""
    as_of = as_of.replace(day=1)
    recent_from = add_months(as_of, -rules.recent_months)
    summary = RunSummary(as_of, recent_from, add_months(recent_from, -rules.baseline_months), rules=asdict(rules))
    tested, alerting, insufficient = evaluate_pairs(window_counts(session, workspace_id, as_of, rules), rules)
    summary.pairs_tested, summary.pairs_insufficient_data = len(tested), insufficient
    labels = _scope_labels(session, workspace_id)
    for p in sorted(alerting, key=lambda p: (p.q_value, -p.rate_ratio)):
        alert_id = _alert_id(workspace_id, as_of, p)
        earlier = session.scalar(
            select(Alert).where(
                Alert.workspace_id == workspace_id,
                Alert.scope_type == p.scope_type,
                Alert.scope_id == p.scope_id,
                Alert.topic == p.topic,
                func.coalesce(Alert.last_significant_as_of, Alert.as_of) >= add_months(as_of, -rules.recent_months),
                Alert.as_of < as_of,
            ).order_by(Alert.as_of.desc()).limit(1)
        )
        if earlier is not None:
            if (earlier.last_significant_as_of or earlier.as_of) < as_of:
                earlier.last_significant_as_of = as_of
            summary.continuing.append((p.scope_type, p.scope_id, p.topic))
            continue
        session.execute(
            pg_insert(Alert)
            .values(
                workspace_id=workspace_id,
                alert_id=alert_id,
                as_of=as_of,
                last_significant_as_of=as_of,
                scope_type=p.scope_type,
                scope_id=p.scope_id,
                scope_label=labels.get((p.scope_type, p.scope_id), p.scope_id),
                topic=p.topic,
                recent_from=recent_from,
                baseline_from=summary.baseline_from,
                recent_reviews=p.recent_reviews,
                recent_mentions=p.recent_mentions,
                baseline_reviews=p.baseline_reviews,
                baseline_mentions=p.baseline_mentions,
                recent_rate=round(p.recent_rate, 5),
                baseline_rate=round(p.baseline_rate, 5),
                rate_ratio=round(p.rate_ratio, 3),
                p_value=p.p_value,
                q_value=p.q_value,
                tests_in_run=len(tested),
                test=TEST_NAME,
                tagger_version=tagger_version,
                status="open",
                evidence_review_ids=_evidence(session, workspace_id, p, recent_from, as_of),
            )
            .on_conflict_do_nothing(index_elements=["workspace_id", "alert_id"])
        )
        summary.alerts.append(session.get(Alert, (workspace_id, alert_id)))
    return summary


def list_alerts(session: Session, workspace_id: str, *, status: str | None = None, as_of: date | None = None) -> list[Alert]:
    q = select(Alert).where(Alert.workspace_id == workspace_id)
    if status:
        q = q.where(Alert.status == status)
    if as_of:
        q = q.where(Alert.as_of == as_of.replace(day=1))
    return list(session.scalars(q.order_by(Alert.as_of.desc(), Alert.q_value, Alert.rate_ratio.desc())))


def set_status(session: Session, workspace_id: str, alert_id: str, status: str, *, investigation_id: str | None = None) -> Alert:
    if status not in ALERT_STATUSES:
        raise ValueError(f"unknown alert status {status!r}")
    alert = session.get(Alert, (workspace_id, alert_id))
    if alert is None:
        raise KeyError(f"alert {alert_id} not found in workspace {workspace_id}")
    alert.status = status
    if investigation_id:
        alert.investigation_id = investigation_id
    return alert


def investigation_request(alert: Alert) -> tuple[str, InvestigationScope]:
    """Question and fixed scope for investigating an alert with the LangGraph workflow."""
    topic = TOPIC_BY_KEY[alert.topic]
    question = (
        f"What are customers reporting about '{topic.label.lower()}' ({topic.description.rstrip('.').lower()}) "
        f"for {alert.scope_label} between {alert.recent_from:%B %Y} and {add_months(alert.as_of, -1):%B %Y}, "
        "and what might explain the increase?"
    )
    scope = InvestigationScope(
        product_ids=[alert.scope_id] if alert.scope_type == "product" else [],
        product_category=alert.scope_id if alert.scope_type == "category" else None,
        date_from=alert.recent_from,
        date_to=alert.as_of,
        baseline_from=alert.baseline_from,
        rating_focus="all",
    )
    return question, scope


def investigation_signal(alert: Alert) -> dict:
    """The statistics behind an alert, handed to the investigation so its answer can cite them."""
    return {
        "kind": "emerging_issue_alert",
        "alert_id": alert.alert_id,
        "topic": alert.topic,
        "scope": alert.scope_label,
        "recent_window": f"{alert.recent_from:%Y-%m} to {add_months(alert.as_of, -1):%Y-%m}",
        "baseline_window": f"{alert.baseline_from:%Y-%m} to {add_months(alert.recent_from, -1):%Y-%m}",
        "recent_reviews": alert.recent_reviews,
        "recent_reviews_mentioning_topic": alert.recent_mentions,
        "recent_share": round(alert.recent_rate, 4),
        "baseline_reviews": alert.baseline_reviews,
        "baseline_reviews_mentioning_topic": alert.baseline_mentions,
        "baseline_share": round(alert.baseline_rate, 4),
        "rate_ratio": round(alert.rate_ratio, 2),
        "q_value": float(f"{alert.q_value:.2g}"),
        "note": "Mentions come from an automatic topic tagger and are approximate.",
    }
