"""End-to-end tests of the LangGraph investigation workflow.

Uses the real Postgres checkpointer and database, with deterministic fake LLM
components, a hashing embedder and a keyword reranker (no network, no cost).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from backend.agents.graph import (
    InvestigationDeps,
    allowed_numbers,
    allowed_percentages,
    select_diverse_evidence,
    verify_analysis,
)
from backend.agents.investigation import (
    get_investigation,
    postgres_checkpointer,
    resume_investigation,
    start_investigation,
)
from backend.agents.schemas import (
    AnalysisResult,
    ApprovalDecision,
    EvidenceItem,
    Finding,
    InvestigationScope,
    RecommendedAction,
    RetrievalPlan,
    ScopeStats,
    WindowChange,
    WindowStats,
)
from backend.database.models import Action, Investigation
from backend.database.session import session_scope
from backend.intelligence.embeddings import HashingEmbedder
from backend.intelligence.reranking import KeywordOverlapReranker
from backend.services import actions, review_store
from backend.services.scope import scope_stats
from backend.tests.test_review_store import product, review


class FakePlanner:
    model_name = "fake-planner"

    def __init__(self, plan: RetrievalPlan):
        self.plan, self.calls = plan, []

    def __call__(self, question, catalogue, segments):
        self.calls.append({"question": question, "catalogue": catalogue, "segments": segments})
        return self.plan


class FakeAnalyst:
    model_name = "fake-analyst"

    def __init__(self, result: AnalysisResult | None = None, fail_times: int = 0):
        self.result, self.fail_times, self.calls = result, fail_times, []

    def __call__(self, question, stats, evidence):
        self.calls.append({"stats": stats, "evidence": evidence})
        if len(self.calls) <= self.fail_times:
            raise TimeoutError("simulated LLM timeout")
        return self.result


BATTERY_PLAN = RetrievalPlan(
    search_queries=["battery dies quickly"],
    product_ids=["does-not-exist"],
    product_category="laptops",
    rating_focus="negative",
    reasoning="battery complaints about laptops",
)

ANALYSIS = AnalysisResult(
    summary="Customers report short battery life.",
    findings=[
        Finding(statement="Battery lasts only about three hours for some customers.", evidence=["E1"], confidence="medium"),
        Finding(statement="Fabricated citation.", evidence=["E99"], confidence="high"),
        Finding(statement="73% of customers complain about battery.", evidence=["E1"], confidence="high"),
    ],
    uncertainty="Small sample of search results; cause unknown.",
    recommended_action=RecommendedAction(
        title="Investigate battery drain on Laptop p1",
        description="Reproduce reported battery drain and check power management.",
        department="Product Engineering",
        priority="high",
        next_step="Run battery rundown tests on returned units.",
        evidence=["E1", "E42"],
    ),
)


@pytest.fixture(scope="module")
def seeded(db_engine):
    """A workspace with laptop reviews, committed (graph nodes use their own sessions)."""
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    texts = [
        ("r1", "p1", "battery dies after three hours of light use", 1.0),
        ("r2", "p1", "the battery drains quickly even when idle", 2.0),
        ("r3", "p1", "great keyboard and bright display", 5.0),
        ("r4", "p2", "fan is loud and the case gets hot", 2.0),
    ]
    with session_scope(db_engine) as s:
        review_store.load_batch(
            s, workspace_id=ws, import_batch_id="b1", source="test", dataset_id=None,
            products=[product("p1", ws=ws), product("p2", ws=ws)],
            reviews=[review(rid, pid, t, rating, ws=ws) for rid, pid, t, rating in texts],
        )
        review_store.embed_missing(s, ws, HashingEmbedder())
    return ws


@pytest.fixture(scope="module")
def checkpointer(db_engine):
    with postgres_checkpointer(db_engine.url.render_as_string(hide_password=False)) as saver:
        yield saver


def deps(engine, planner, analyst):
    return InvestigationDeps(
        engine=engine, embedder=HashingEmbedder(), planner=planner, analyst=analyst,
        reranker=KeywordOverlapReranker(), min_relevance=1.0,
    )


def test_full_run_pauses_for_approval_with_verified_evidence(db_engine, checkpointer, seeded):
    analyst = FakeAnalyst(ANALYSIS)
    out = start_investigation(
        deps(db_engine, FakePlanner(BATTERY_PLAN), analyst), checkpointer,
        workspace_id=seeded, question="Why are laptop customers unhappy with the battery?",
    )
    assert out.status == "awaiting_approval"
    state = out.state

    # Planner's unknown product id was discarded; category and focus kept.
    assert state["scope"]["product_ids"] == [] and state["scope"]["product_category"] == "laptops"
    # Evidence is real, negative-only, relevant reviews from this workspace.
    ids = [e["review_id"] for e in state["evidence"]]
    assert set(ids) <= {"r1", "r2", "r4"} and "r3" not in ids and ids[0] in {"r1", "r2"}
    # Deterministic stats cover all English laptop reviews in scope.
    assert state["stats"]["reviews_in_scope"] == 4 and state["stats"]["negative_share"] == 0.75

    # Verification removed the fabricated citation and the unsupported percentage.
    assert [f["statement"] for f in state["analysis"]["findings"]] == [
        "Battery lasts only about three hours for some customers."
    ]
    reasons = {r["reason"] for r in state["verification"]["removed"]}
    assert reasons == {"no valid evidence citation", "unsupported numbers [73.0]"}
    assert state["analysis"]["recommended_action"]["evidence"] == ["E1"]  # E42 dropped

    # Approval payload exposes the action and its evidence.
    assert out.pending_approval["action"]["title"].startswith("Investigate battery drain")
    assert out.pending_approval["evidence"][0]["review_id"] == ids[0]

    with session_scope(db_engine) as s:
        action = s.get(Action, (seeded, out.state["action_id"]))
        assert action.status == "pending_approval" and action.evidence_review_ids == [ids[0]]
        assert s.get(Investigation, (seeded, out.investigation_id)).status == "awaiting_approval"


def test_resume_after_restart_approves_action_and_logs_audit_trail(db_engine, seeded):
    with postgres_checkpointer(db_engine.url.render_as_string(hide_password=False)) as cp1:
        out = start_investigation(
            deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(ANALYSIS)), cp1,
            workspace_id=seeded, question="Battery problems?",
        )
    assert out.status == "awaiting_approval"

    # New connection and new graph instance: simulates a process restart.
    analyst = FakeAnalyst(ANALYSIS)
    with postgres_checkpointer(db_engine.url.render_as_string(hide_password=False)) as cp2:
        done = resume_investigation(
            deps(db_engine, FakePlanner(BATTERY_PLAN), analyst), cp2,
            workspace_id=seeded, investigation_id=out.investigation_id,
            decision=ApprovalDecision(decision="approve", reviewer="pm@example.com", notes="Go ahead"),
        )
        assert done.status == "completed"
        assert analyst.calls == []  # resuming does not re-run the LLM
        with pytest.raises(ValueError):
            resume_investigation(
                deps(db_engine, FakePlanner(BATTERY_PLAN), analyst), cp2,
                workspace_id=seeded, investigation_id=out.investigation_id,
                decision=ApprovalDecision(decision="approve", reviewer="x"),
            )

    with session_scope(db_engine) as s:
        action_id = done.state["action_id"]
        assert s.get(Action, (seeded, action_id)).status == "approved"
        events = [(e.event_type, e.from_status, e.to_status, e.actor) for e in actions.history(s, seeded, action_id)]
        assert events == [
            ("proposed", None, "pending_approval", "cxpilot-investigator"),
            ("approved", "pending_approval", "approved", "pm@example.com"),
        ]
        inv = s.get(Investigation, (seeded, out.investigation_id))
        assert inv.status == "completed" and inv.result["decision"]["reviewer"] == "pm@example.com"
        assert inv.evidence_review_ids and set(inv.evidence_review_ids) <= {"r1", "r2", "r4"}


def test_rejection_is_recorded(db_engine, checkpointer, seeded):
    d = deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(ANALYSIS))
    out = start_investigation(d, checkpointer, workspace_id=seeded, question="Battery?")
    done = resume_investigation(
        d, checkpointer, workspace_id=seeded, investigation_id=out.investigation_id,
        decision=ApprovalDecision(decision="reject", reviewer="qa@example.com", notes="Known issue, already fixed"),
    )
    assert done.status == "completed"
    with session_scope(db_engine) as s:
        assert s.get(Action, (seeded, done.state["action_id"])).status == "rejected"


def test_insufficient_evidence_skips_llm_analysis(db_engine, checkpointer, seeded):
    analyst = FakeAnalyst(ANALYSIS)
    plan = BATTERY_PLAN.model_copy(update={"search_queries": ["bluetooth pairing"]})
    out = start_investigation(
        deps(db_engine, FakePlanner(plan), analyst), checkpointer, workspace_id=seeded, question="Bluetooth?"
    )
    assert out.status == "insufficient_evidence"
    assert analyst.calls == [] and out.state["evidence"] == []
    assert out.state.get("action_id") is None
    with session_scope(db_engine) as s:
        assert s.get(Investigation, (seeded, out.investigation_id)).status == "insufficient_evidence"


def test_no_action_when_analyst_recommends_none(db_engine, checkpointer, seeded):
    result = ANALYSIS.model_copy(update={"recommended_action": None})
    out = start_investigation(
        deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(result)), checkpointer,
        workspace_id=seeded, question="Battery?",
    )
    assert out.status == "completed" and out.pending_approval is None


def test_user_scope_overrides_planner(db_engine, checkpointer, seeded):
    out = start_investigation(
        deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(ANALYSIS)), checkpointer,
        workspace_id=seeded, question="Problems with p2?",
        scope=InvestigationScope(product_ids=["p2"], rating_focus="all"),
    )
    assert out.state["scope"]["product_ids"] == ["p2"] and out.state["scope"]["rating_focus"] == "all"
    assert {e["product_id"] for e in out.state["evidence"]} <= {"p2"}


def test_transient_llm_failure_is_retried(db_engine, checkpointer, seeded):
    analyst = FakeAnalyst(ANALYSIS, fail_times=1)
    out = start_investigation(
        deps(db_engine, FakePlanner(BATTERY_PLAN), analyst), checkpointer, workspace_id=seeded, question="Battery?"
    )
    assert out.status == "awaiting_approval" and len(analyst.calls) == 2


def test_persistent_failure_marks_investigation_failed(db_engine, checkpointer, seeded):
    analyst = FakeAnalyst(ANALYSIS, fail_times=99)
    out = start_investigation(
        deps(db_engine, FakePlanner(BATTERY_PLAN), analyst), checkpointer, workspace_id=seeded, question="Battery?"
    )
    assert out.status == "failed" and "timeout" in out.error
    assert len(analyst.calls) == 3  # RetryPolicy(max_attempts=3)
    with session_scope(db_engine) as s:
        row = s.get(Investigation, (seeded, out.investigation_id))
        assert row.status == "failed" and "TimeoutError" in row.result["error"]


def test_other_workspace_cannot_resume_or_read(db_engine, checkpointer, seeded):
    d = deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(ANALYSIS))
    out = start_investigation(d, checkpointer, workspace_id=seeded, question="Battery?")
    with pytest.raises(KeyError):
        resume_investigation(
            d, checkpointer, workspace_id="someone_else", investigation_id=out.investigation_id,
            decision=ApprovalDecision(decision="approve", reviewer="intruder"),
        )
    with pytest.raises(KeyError):
        get_investigation(d, checkpointer, "someone_else", out.investigation_id)
    with session_scope(db_engine) as s:
        assert s.scalars(select(Action).where(Action.workspace_id == "someone_else")).all() == []


# ----------------------------------------------------------- verification unit


STATS = ScopeStats(
    reviews_in_scope=120, products_in_scope=3, date_first="2021-01-05", date_last="2023-03-01",
    rating_distribution={"1_star": 30, "5_star": 90}, negative_share=0.25, average_rating=4.0,
)
EV = [EvidenceItem(label="E1", review_id="r1", product_id="p1", product_name="X", rating=1.0,
                   review_date="2022-01-01", excerpt="died after 2 weeks, 40 hours of use", relevance=2.0)]


@pytest.mark.parametrize(
    "statement,kept",
    [
        ("25% of reviews in scope are rated 1-3 stars.", True),
        ("120 reviews were analysed.", True),
        ("One customer reports it died after 2 weeks.", True),
        ("Reviews span 2021 to 2023.", True),
        ("About 40% of customers mention battery.", False),  # "40 hours" in the excerpt is not a share
        ("It died after 40 hours of use.", True),
        ("Complaints rose 3x since launch.", True),  # 3 is on the rating scale; wording still needs review
        ("Failures happen within 17 days.", False),
    ],
)
def test_number_verification(statement, kept):
    result = AnalysisResult(
        summary="s", findings=[Finding(statement=statement, evidence=["E1"], confidence="low")], uncertainty="u"
    )
    verified, _ = verify_analysis(result, EV, STATS)
    assert bool(verified.findings) is kept


def test_allowed_numbers_include_stats_and_cited_text():
    allowed = allowed_numbers(STATS, ["lasted 7 days"])
    assert {120.0, 3.0, 0.25, 4.0, 7.0, 2021.0} <= allowed
    assert allowed_percentages(STATS, ["only 60% charge after a night"]) == {25.0, 60.0}


def test_signal_numbers_may_be_quoted_but_others_are_still_rejected():
    stats = STATS.model_copy(update={"signal": {
        "recent_reviews": 114, "recent_reviews_mentioning_topic": 18, "recent_share": 0.1579,
        "baseline_share": 0.0338, "rate_ratio": 4.67, "recent_window": "2025-02 to 2025-04",
    }})
    ok = "Charging complaints rose to 15.8% of 114 recent reviews (18 reviews), 4.67x the 3.4% baseline."
    for statement, kept in [(ok, True), ("Charging complaints rose to 31% of reviews.", False)]:
        result = AnalysisResult(summary="s", findings=[Finding(statement=statement, evidence=["E1"], confidence="low")],
                                uncertainty="u")
        verified, _ = verify_analysis(result, EV, stats)
        assert bool(verified.findings) is kept, statement
    # without the signal the same numbers are unsupported
    result = AnalysisResult(summary="s", findings=[Finding(statement=ok, evidence=["E1"], confidence="low")], uncertainty="u")
    assert verify_analysis(result, EV, STATS)[0].findings == []


def test_non_transient_errors_are_not_retried(db_engine, checkpointer, seeded):
    class BrokenAnalyst(FakeAnalyst):
        def __call__(self, question, stats, evidence):
            self.calls.append(1)
            raise KeyError("bug")

    analyst = BrokenAnalyst(ANALYSIS)
    out = start_investigation(
        deps(db_engine, FakePlanner(BATTERY_PLAN), analyst), checkpointer, workspace_id=seeded, question="Battery?"
    )
    assert out.status == "failed" and len(analyst.calls) == 1


def test_provider_errors_from_openai_and_anthropic_are_retried():
    import anthropic
    import httpx
    import openai

    from backend.agents.graph import is_transient_llm_error

    req = httpx.Request("POST", "https://example.invalid")
    resp = lambda code: httpx.Response(code, request=req)  # noqa: E731
    assert is_transient_llm_error(anthropic.RateLimitError("slow down", response=resp(429), body=None))
    assert is_transient_llm_error(anthropic.APITimeoutError(request=req))
    assert is_transient_llm_error(openai.InternalServerError("boom", response=resp(500), body=None))
    assert not is_transient_llm_error(anthropic.AuthenticationError("bad key", response=resp(401), body=None))
    assert not is_transient_llm_error(ValueError("bug"))


def test_llm_provider_selection(monkeypatch):
    from backend.config.settings import Settings

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CXPILOT_ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    s = Settings(_env_file=None)
    assert s.resolved_llm_provider == "openrouter" and s.default_llm_model == s.llm_model
    s = Settings(_env_file=None, anthropic_api_key="test-key")
    assert s.resolved_llm_provider == "anthropic" and s.default_llm_model == s.anthropic_model
    s = Settings(_env_file=None, anthropic_api_key="test-key", llm_provider="openrouter")
    assert s.resolved_llm_provider == "openrouter"


def test_summary_and_uncertainty_numbers_are_verified():
    result = AnalysisResult(
        summary="Customers report batteries dying. Based on 1 sampled review this is illustrative. 64% are unhappy.",
        findings=[Finding(statement="Battery dies fast.", evidence=["E1"], confidence="low")],
        uncertainty="Only 1 review was found. A 40% failure rate cannot be confirmed.",
    )
    verified, report = verify_analysis(result, EV, STATS)
    assert verified.summary == "Customers report batteries dying. Based on 1 sampled review this is illustrative."
    assert verified.uncertainty == "Only 1 review was found."
    assert {(r["field"], r["reason"]) for r in report["removed_sentences"]} == {
        ("summary", "unsupported numbers [64.0]"),
        ("uncertainty", "unsupported numbers [40.0]"),
    }


def test_evidence_selection_is_diverse_across_queries():
    from types import SimpleNamespace as H

    q1 = [H(review_id=f"a{i}", excerpt=f"Ice maker stopped working after {i} months", relevance=9.0 - i / 10, score=0)
          for i in range(10)]
    q2 = [H(review_id="b1", excerpt="It started leaking water onto the counter", relevance=5.0, score=0),
          H(review_id="a0", excerpt="Ice maker stopped working after 0 months", relevance=9.0, score=0)]
    picked = select_diverse_evidence([q1, q2], max_items=5)
    ids = [h.review_id for h in picked]
    assert "b1" in ids                     # the second query gets a slot
    assert ids.count("a0") == 1            # same review never twice
    assert len([i for i in ids if i.startswith("a")]) == 1  # near-duplicate "stopped working" excerpts collapse
    assert [h.relevance for h in picked] == sorted((h.relevance for h in picked), reverse=True)


def test_thousands_separators_are_one_number():
    from backend.agents.graph import _numbers_in

    assert _numbers_in("24,260 reviews, 27.3% negative, 1-3 stars") == {24260.0, 27.3, 1.0, 3.0}
    big = STATS.model_copy(update={"reviews_in_scope": 24260})
    result = AnalysisResult(summary="There are 24,260 reviews in scope.", findings=[], uncertainty="u")
    verified, report = verify_analysis(result, EV, big)
    assert verified.summary == "There are 24,260 reviews in scope." and report["removed_sentences"] == []


# ------------------------------------------------------------ baseline window


@pytest.fixture(scope="module")
def two_windows(db_engine):
    """p1: 1 of 4 reviews negative in 2021, 3 of 4 in Jan-Mar 2022. p2 must not leak in."""
    ws = f"ws_{uuid.uuid4().hex[:8]}"
    rows = [
        ("b1", "p1", 2.0, (2021, 1, 1)), ("b2", "p1", 5.0, (2021, 5, 1)),
        ("b3", "p1", 5.0, (2021, 9, 1)), ("b4", "p1", 4.0, (2021, 12, 31)),
        ("r1", "p1", 1.0, (2022, 1, 1)), ("r2", "p1", 1.0, (2022, 2, 1)),
        ("r3", "p1", 2.0, (2022, 3, 1)), ("r4", "p1", 5.0, (2022, 3, 31)),
        ("old", "p1", 1.0, (2020, 12, 31)), ("new", "p1", 1.0, (2022, 4, 1)),
        ("x1", "p2", 1.0, (2021, 5, 1)), ("x2", "p2", 1.0, (2022, 2, 1)),
    ]
    reviews = [
        {**review(rid, pid, f"battery dies quickly in unit {rid}", rating, ws=ws),
         "review_date": datetime(*d, tzinfo=timezone.utc)}
        for rid, pid, rating, d in rows
    ]
    with session_scope(db_engine) as s:
        review_store.load_batch(
            s, workspace_id=ws, import_batch_id="b1", source="test", dataset_id=None,
            products=[product("p1", ws=ws), product("p2", ws=ws)], reviews=reviews,
        )
        review_store.embed_missing(s, ws, HashingEmbedder())
    return ws


SCOPE_WITH_BASELINE = InvestigationScope(
    product_ids=["p1"], date_from=date(2022, 1, 1), date_to=date(2022, 4, 1), baseline_from=date(2021, 1, 1)
)


def test_baseline_window_is_adjacent_and_never_overlaps_the_scope(db_engine, two_windows):
    with session_scope(db_engine) as s:
        stats = scope_stats(s, two_windows, SCOPE_WITH_BASELINE)
    assert (stats.reviews_in_scope, stats.negative_share, stats.average_rating) == (4, 0.75, 2.25)
    b = stats.baseline
    assert (b.reviews_in_scope, b.products_in_scope, b.negative_share, b.average_rating) == (4, 1, 0.25, 4.0)
    assert (b.date_first, b.date_last) == ("2021-01-01", "2021-12-31")
    assert stats.change == WindowChange(negative_share_points=50.0, average_rating=-1.75, topic_share_points=None)


def test_no_change_is_reported_without_a_baseline_or_when_it_is_empty(db_engine, two_windows):
    with session_scope(db_engine) as s:
        plain = scope_stats(s, two_windows, SCOPE_WITH_BASELINE.model_copy(update={"baseline_from": None}))
        empty = scope_stats(s, two_windows, InvestigationScope(
            product_ids=["p1"], date_from=date(2020, 6, 1), date_to=date(2021, 1, 1), baseline_from=date(2020, 1, 1)))
    assert plain.baseline is None and plain.change is None
    assert empty.reviews_in_scope == 1 and empty.baseline.reviews_in_scope == 0 and empty.change is None


@pytest.mark.parametrize("dates", [{}, {"date_from": date(2021, 1, 1)}, {"date_from": date(2020, 1, 1)}])
def test_baseline_must_start_before_the_scope(dates):
    with pytest.raises(ValueError, match="baseline_from"):
        InvestigationScope(baseline_from=date(2021, 1, 1), **dates)


@pytest.mark.parametrize(
    ("statement", "kept"),
    [
        ("The 1-3 star share was 20.7% in the 312 baseline reviews and 25% in the recent ones.", True),
        ("The average rating fell by 0.42 from 4.12.", True),
        ("The 1-3 star share rose by 4.3 percentage points; topic mentions rose by 11.1 points.", True),
        ("The 1-3 star share rose by 4.3%.", False),  # points are not a percentage
        ("The average rating fell by 0.9.", False),
    ],
)
def test_baseline_and_change_numbers_may_be_quoted(statement, kept):
    stats = STATS.model_copy(update={
        "baseline": WindowStats(
            reviews_in_scope=312, products_in_scope=1, date_first="2020-07-01", date_last="2020-12-30",
            rating_distribution={"1_star": 60, "5_star": 252}, negative_share=0.207, average_rating=4.12),
        "change": WindowChange(negative_share_points=4.3, average_rating=-0.42, topic_share_points=11.1),
    })
    result = AnalysisResult(
        summary="s", findings=[Finding(statement=statement, evidence=["E1"], confidence="low")], uncertainty="u")
    assert bool(verify_analysis(result, EV, stats)[0].findings) is kept
    assert verify_analysis(result, EV, STATS)[0].findings == []  # unsupported without the baseline


def test_run_with_baseline_gives_it_to_the_analyst_but_cites_only_the_scope(db_engine, checkpointer, two_windows):
    said = "The share of 1-3 star reviews rose from 25% to 75%, up 50 percentage points."
    analyst = FakeAnalyst(AnalysisResult(
        summary=said, findings=[Finding(statement=said, evidence=["E1"], confidence="medium")], uncertainty="Cause unknown."))
    out = start_investigation(
        deps(db_engine, FakePlanner(BATTERY_PLAN), analyst), checkpointer, workspace_id=two_windows,
        question="Why did battery complaints rise?", scope=SCOPE_WITH_BASELINE,
        signal={"recent_share": 0.75, "baseline_share": 0.25},
    )
    assert out.status == "completed"
    seen = analyst.calls[0]
    assert seen["stats"].baseline.reviews_in_scope == 4 and seen["stats"].change.topic_share_points == 50.0
    assert seen["stats"].signal == {"recent_share": 0.75, "baseline_share": 0.25}
    assert seen["evidence"] and {e.review_id for e in seen["evidence"]} <= {"r1", "r2", "r3", "r4"}
    assert out.state["analysis"]["summary"] == said and len(out.state["analysis"]["findings"]) == 1
    with session_scope(db_engine) as s:
        row = s.get(Investigation, (two_windows, out.investigation_id))
        assert row.result["stats"]["baseline"]["negative_share"] == 0.25
        assert row.scope["baseline_from"] == "2021-01-01"


def test_unrated_reviews_do_not_break_or_dilute_the_statistics(db_engine):
    ws = f"ws_{uuid.uuid4().hex[:8]}"  # ratings are optional in CSV imports
    with session_scope(db_engine) as s:
        review_store.load_batch(
            s, workspace_id=ws, import_batch_id="b1", source="test", dataset_id=None, products=[product("p1", ws=ws)],
            reviews=[review(f"r{i}", "p1", f"review number {i}", r, ws=ws) for i, r in enumerate([1.0, 5.0, None, None])],
        )
        stats = scope_stats(s, ws, InvestigationScope())
    assert stats.reviews_in_scope == 4 and stats.rating_distribution == {"1_star": 1, "5_star": 1}
    assert stats.negative_share == 0.5 and stats.average_rating == 3.0


def test_malformed_llm_output_is_retryable_and_output_is_capped(monkeypatch):
    from langchain_core.exceptions import OutputParserException

    from backend.agents import llm
    from backend.agents.graph import is_transient_llm_error

    class Malformed:
        def invoke(self, _messages):
            return AnalysisResult.model_validate({"summary": "s", "uncertainty": "u", "findings": "[{]}"})

    with pytest.raises(OutputParserException) as err:
        llm._invoke(Malformed(), [])
    assert is_transient_llm_error(err.value)

    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    llm.get_settings.cache_clear()
    try:
        assert llm._chat().max_tokens == llm.MAX_OUTPUT_TOKENS
    finally:
        monkeypatch.undo()
        llm.get_settings.cache_clear()


def _waiting(db_engine, cp, ws):
    out = start_investigation(deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(ANALYSIS)), cp,
                              workspace_id=ws, question="Battery problems?")
    assert out.status == "awaiting_approval"
    return out.investigation_id, out.state["action_id"]


def _decide(db_engine, cp, ws, inv, decision):
    return resume_investigation(deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(ANALYSIS)), cp, workspace_id=ws,
                                investigation_id=inv, decision=ApprovalDecision(decision=decision, reviewer="lead"))


def _decisions(db_engine, ws, action_id):
    with session_scope(db_engine) as s:
        return [e.to_status for e in actions.history(s, ws, action_id) if e.to_status in ("approved", "rejected")]


@pytest.mark.parametrize("dies_in", ["apply", "finalize"])
@pytest.mark.parametrize("then", ["open", "same", "opposite"])
def test_a_decision_cut_short_by_a_crash_is_finished_once(db_engine, checkpointer, seeded, monkeypatch, dies_in, then):
    from backend.agents import graph as graph_module

    inv, action_id = _waiting(db_engine, checkpointer, seeded)
    real, calls = graph_module.session_scope, []

    def dying(engine):  # apply opens the first session after a decision, finalize the second
        calls.append(1)
        if len(calls) == ("apply", "finalize").index(dies_in) + 1:
            raise SystemExit("process killed")
        return real(engine)

    monkeypatch.setattr(graph_module, "session_scope", dying)
    with pytest.raises(SystemExit):
        _decide(db_engine, checkpointer, seeded, inv, "approve")
    monkeypatch.setattr(graph_module, "session_scope", real)

    if then == "open":
        d = deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(ANALYSIS))
        assert get_investigation(d, checkpointer, seeded, inv).status == "completed"
    elif then == "same":
        assert _decide(db_engine, checkpointer, seeded, inv, "approve").status == "completed"
    else:
        with pytest.raises(ValueError, match="already decided"):
            _decide(db_engine, checkpointer, seeded, inv, "reject")
    with session_scope(db_engine) as s:
        action = actions.get_action(s, seeded, action_id)
        assert action.status == "approved" and "in_progress" in actions.allowed_next(s, action)
    assert _decisions(db_engine, seeded, action_id) == ["approved"]


def test_two_opposite_decisions_at_once_count_as_one(db_engine, seeded):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    url = db_engine.url.render_as_string(hide_password=False)
    for _ in range(5):
        with postgres_checkpointer(url) as cp:
            inv, action_id = _waiting(db_engine, cp, seeded)
        together = Barrier(2)

        def decide(decision):
            with postgres_checkpointer(url) as cp:
                together.wait()
                try:
                    return _decide(db_engine, cp, seeded, inv, decision).status
                except ValueError:
                    return "refused"

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(decide, ["approve", "reject"])) == ["completed", "refused"]
        assert len(_decisions(db_engine, seeded, action_id)) == 1


def test_a_fix_decided_by_hand_after_a_failed_run_is_not_decided_again(db_engine, checkpointer, seeded):
    inv, action_id = _waiting(db_engine, checkpointer, seeded)
    with session_scope(db_engine) as s:
        s.get(Investigation, (seeded, inv)).status = "failed"
    with session_scope(db_engine) as s:
        for status in ("approved", "in_progress"):
            actions.transition(s, seeded, action_id, status, actor="lead")
    with pytest.raises(ValueError, match="already decided"):
        _decide(db_engine, checkpointer, seeded, inv, "reject")
    with session_scope(db_engine) as s:
        assert actions.get_action(s, seeded, action_id).status == "in_progress"


KILLED = 77


def _approve_and_get_killed(url: str, ws: str, inv: str, method: str, nth: int) -> None:
    """Runs in its own process: approves, and dies like a killed server just before the nth save."""
    import os

    from langgraph.checkpoint.postgres import PostgresSaver
    from sqlalchemy import create_engine

    real, calls = getattr(PostgresSaver, method), []

    def dying(self, *args, **kw):
        calls.append(1)
        if len(calls) == nth:
            os._exit(KILLED)
        return real(self, *args, **kw)

    setattr(PostgresSaver, method, dying)
    with postgres_checkpointer(url) as cp:
        _decide(create_engine(url), cp, ws, inv, "approve")


def test_a_process_killed_at_any_save_leaves_one_decision_and_no_stuck_fix(db_engine, checkpointer, seeded):
    import multiprocessing

    url = db_engine.url.render_as_string(hide_password=False)
    spawn = multiprocessing.get_context("spawn")  # a fresh process: nothing is flushed when it dies
    runs = []
    for method, nth in (("put", 1), ("put", 2), ("put", 3), ("put_writes", 1), ("put_writes", 2), ("put_writes", 3)):
        inv, action_id = _waiting(db_engine, checkpointer, seeded)
        p = spawn.Process(target=_approve_and_get_killed, args=(url, seeded, inv, method, nth))
        runs.append((p, method, nth, inv, action_id))
    for half in (runs[:3], runs[3:]):
        for p, *_ in half:
            p.start()
        for p, *_ in half:
            p.join(60)
    d = deps(db_engine, FakePlanner(BATTERY_PLAN), FakeAnalyst(ANALYSIS))
    for p, method, nth, inv, action_id in runs:
        where = (method, nth)
        assert p.exitcode == KILLED, where
        out = get_investigation(d, checkpointer, seeded, inv)
        if out.status == "awaiting_approval":  # the approval was never saved: a person can simply decide
            assert out.pending_approval and _decisions(db_engine, seeded, action_id) == [], where
            assert _decide(db_engine, checkpointer, seeded, inv, "reject").status == "completed", where
            expected = "rejected"
        else:
            with pytest.raises(ValueError):
                _decide(db_engine, checkpointer, seeded, inv, "reject")
            expected = "approved"
        assert _decisions(db_engine, seeded, action_id) == [expected], where
        with session_scope(db_engine) as s:
            action = actions.get_action(s, seeded, action_id)
            assert action.status == expected and actions.allowed_next(s, action), where
