"""CXPilot web app (Streamlit). Talks to the CXPilot API only; it never touches the database.

    uvicorn backend.api.main:app --port 8000
    streamlit run frontend/streamlit_app.py

Settings: CXPILOT_API_URL (default http://localhost:8000), CXPILOT_API_KEY, CXPILOT_WORKSPACE (default demo).
"""

from __future__ import annotations

import os
import time
from datetime import date

import altair as alt
import httpx
import pandas as pd
import streamlit as st

API_URL = os.environ.get("CXPILOT_API_URL", "http://localhost:8000").rstrip("/")
API_KEY = os.environ.get("CXPILOT_API_KEY")
SERIES_1, SERIES_2 = "#257de0", "#f47230"  # validated categorical slots 1-2 (dataviz reference palette)
VERDICT = {"worse_than_normal": "▲ Worse than normal", "better_than_normal": "▼ Better than normal", "in_line": "In line"}

st.set_page_config(page_title="CXPilot", page_icon="📈", layout="wide")


# ------------------------------------------------------------------ API client


def _client() -> httpx.Client:
    return httpx.Client(base_url=API_URL, headers={"X-API-Key": API_KEY} if API_KEY else {}, timeout=300)


def call(method: str, path: str, **kw):
    try:
        with _client() as c:
            r = c.request(method, path, **kw)
    except httpx.HTTPError as exc:
        st.error(f"Cannot reach the CXPilot API at {API_URL}: {exc}")
        st.stop()
    if r.status_code >= 400:
        detail = r.json().get("detail") if r.headers.get("content-type", "").startswith("application/json") else r.text
        raise RuntimeError(f"{r.status_code}: {detail}")
    return r.json()


@st.cache_data(ttl=30, show_spinner=False)
def get(path: str, params: tuple = ()) -> dict | list:
    return call("GET", path, params=dict(params))


def post(path: str, **kw):
    out = call("POST", path, **kw)
    get.clear()
    return out


def pct(x) -> str:
    return "–" if x is None else f"{x:.1%}"


# ------------------------------------------------------------------ sidebar

workspaces = [w["workspace_id"] for w in get("/workspaces")]
LLM_ON = get("/health").get("llm_enabled", True)  # off on the public demo: no new LLM calls
default_ws = os.environ.get("CXPILOT_WORKSPACE", "demo")
with st.sidebar:
    st.title("CXPilot")
    st.caption("Customer-experience intelligence for consumer electronics")
    ws = st.selectbox("Workspace", workspaces or [default_ws], index=(workspaces.index(default_ws) if default_ws in workspaces else 0))
    page = st.radio(
        "Go to",
        ["Overview", "Alerts", "Launch Pulse", "Topics & trends", "Investigations", "Actions", "Import reviews"],
        label_visibility="collapsed",
    )
    if not LLM_ON:
        st.info("Public demo: stored investigations can be browsed and approved, but starting new ones "
                "(which call an LLM) is turned off. Changes made here reset when the app restarts.")
    st.divider()
    st.caption(
        "Demo workspace: Amazon Reviews 2023 (McAuley Lab), research use only; historical data ending 2023. "
        "Numbers come from the database; AI text is verified against cited reviews."
    )

W = f"/workspaces/{ws}"
TOPICS = {t["key"]: t["label"] for t in get("/topics")}


def show_reviews(reviews: list[dict], limit: int = 8) -> None:
    for r in reviews[:limit]:
        stars = f"{r['rating']:.0f}★" if r.get("rating") is not None else ""
        with st.container(border=True):
            st.caption(f"{stars} · {r['review_date'][:10]} · {r.get('product_name') or ''} · `{r['review_id']}`")
            st.write(r["review_text_clean"][:600] + ("…" if len(r["review_text_clean"]) > 600 else ""))


def start_and_wait(path: str, body: dict | None = None) -> str:
    out = post(path, json=body or {})
    inv = out["investigation_id"]
    with st.spinner(f"Investigating ({inv})… this calls the LLM and can take a minute"):
        for _ in range(120):
            d = call("GET", f"{W}/investigations/{inv}")
            if d["status"] != "running":
                break
            time.sleep(2)
    get.clear()
    return inv


def open_investigation(inv: str) -> None:
    st.session_state["investigation"] = inv
    st.session_state["goto"] = "Investigations"


if st.session_state.pop("goto", None) == "Investigations":
    page = "Investigations"


# ------------------------------------------------------------------ pages


def overview() -> None:
    o = get(f"{W}/overview")
    st.header("Overview")
    st.caption(f"{o['reviews']:,} reviews ({o['reviews_english']:,} English) for {o['products']} products, "
               f"{(o['reviews_first'] or '')[:10]} → {(o['reviews_last'] or '')[:10]}")
    c = st.columns(5)
    c[0].metric("Open alerts", o["alerts_open"])
    c[1].metric("Awaiting approval", o["investigations_awaiting_approval"])
    c[2].metric("Open actions", o["actions_open"])
    c[3].metric("Overdue actions", o["actions_overdue"])
    c[4].metric("Launch reports", o["launch_reports"])

    left, right = st.columns(2)
    with left:
        st.subheader("Latest alerts")
        alerts = get(f"{W}/alerts", (("status", "open"),))[:8]
        if not alerts:
            st.info("No open alerts. Run alerts from the Alerts page.")
        for a in alerts:
            st.markdown(f"**{TOPICS[a['topic']]}** · {a['scope_label'][:60]}  \n"
                        f"{pct(a['recent_rate'])} vs {pct(a['baseline_rate'])} baseline · ×{a['rate_ratio']:.1f} · as of {a['as_of'][:7]}")
    with right:
        st.subheader("Waiting for a decision")
        pending = get(f"{W}/investigations", (("status", "awaiting_approval"),))
        if not pending:
            st.info("Nothing is waiting for approval.")
        for i in pending[:8]:
            st.markdown(f"`{i['investigation_id']}` {i['question'][:140]}")
            st.button("Review", key=f"rv-{i['investigation_id']}", on_click=open_investigation, args=(i["investigation_id"],))


def alerts_page() -> None:
    st.header("Emerging-issue alerts")
    st.caption("A complaint topic whose share of reviews in the last 3 months rose significantly versus the 12 months before "
               "(one-sided Fisher exact test, Benjamini–Hochberg across the run, minimum sample sizes).")
    with st.expander("Run alerts"):
        with st.form("run"):
            as_of = st.date_input("As of (first of month; the demo data is historical)", date(2022, 7, 1))
            if st.form_submit_button("Run"):
                r = post(f"{W}/alerts/run", json={"as_of": as_of.isoformat()})
                st.success(f"{r['pairs_tested']} scope×topic pairs tested · {len(r['new_alerts'])} new alert(s), "
                           f"{len(r['continuing'])} continuing · {r['pairs_insufficient_data']} scopes with too few reviews")
    status = st.segmented_control("Status", ["open", "investigating", "dismissed", "resolved", "all"], default="open")
    alerts = get(f"{W}/alerts", () if status in (None, "all") else (("status", status),))
    if not alerts:
        st.info("No alerts with this status.")
        return
    df = pd.DataFrame(alerts)
    table = pd.DataFrame({
        "Alert": df.alert_id, "As of": df.as_of.str[:7], "Topic": df.topic.map(TOPICS), "Scope": df.scope_label.str[:50],
        "Recent": [f"{pct(r)} ({k}/{n})" for r, k, n in zip(df.recent_rate, df.recent_mentions, df.recent_reviews)],
        "Baseline": [f"{pct(r)} ({k}/{n})" for r, k, n in zip(df.baseline_rate, df.baseline_mentions, df.baseline_reviews)],
        "×": df.rate_ratio.round(1), "q": df.q_value.map(lambda q: f"{q:.2g}"), "Status": df.status,
    })
    picked = st.dataframe(table, hide_index=True, on_select="rerun", selection_mode="single-row", use_container_width=True)
    rows = picked.selection.rows
    if not rows:
        st.caption("Select an alert to see its evidence.")
        return
    a = get(f"{W}/alerts/{alerts[rows[0]]['alert_id']}")
    st.subheader(f"{a['topic_label']} · {a['scope_label']}")
    st.write(f"**{pct(a['recent_rate'])}** of reviews ({a['recent_mentions']}/{a['recent_reviews']}) from {a['recent_from']} to {a['as_of']} "
             f"vs **{pct(a['baseline_rate'])}** ({a['baseline_mentions']}/{a['baseline_reviews']}) in the baseline year · "
             f"×{a['rate_ratio']:.1f} · p={a['p_value']:.2g}, q={a['q_value']:.2g} over {a['tests_in_run']} tests")
    last = a.get("last_significant_as_of")
    if last and last > a["as_of"]:
        st.caption(f"Still significantly elevated in later runs, up to the run as of {last[:7]} (same episode, no new alert).")
    trend = get(f"{W}/topics/{a['topic']}/trend", tuple({
        ("product_id" if a["scope_type"] == "product" else "category"): a["scope_id"], "date_from": a["baseline_from"],
        "date_to": max(a["as_of"], last or a["as_of"])}.items()))
    trend_chart(trend, f"{a['topic_label']}: monthly share of reviews")
    c1, c2 = st.columns(2)
    if a["investigation_id"]:
        c1.button("Open investigation", on_click=open_investigation, args=(a["investigation_id"],))
    elif c1.button("Investigate with AI", type="primary", disabled=not LLM_ON):
        open_investigation(start_and_wait(f"{W}/alerts/{a['alert_id']}/investigate"))
        st.rerun()
    if a["status"] == "open" and c2.button("Dismiss"):
        post(f"{W}/alerts/{a['alert_id']}/status", json={"status": "dismissed"})
        st.rerun()
    st.subheader("Evidence")
    show_reviews(a["evidence"])


def trend_chart(points: list[dict], title: str) -> None:
    if not points:
        st.info("No reviews in this scope.")
        return
    df = pd.DataFrame(points)
    df["month"] = pd.to_datetime(df["month"])
    df["reliable"] = df["reviews"] >= 30
    df["share"] = df["rate"].where(df["reliable"])
    base = alt.Chart(df).encode(x=alt.X("month:T", title=None))
    line = base.mark_line(color=SERIES_1, strokeWidth=2).encode(y=alt.Y("share:Q", title="share of reviews", axis=alt.Axis(format="%")))
    dots = base.mark_circle(color=SERIES_1, size=64).encode(
        y="share:Q",
        tooltip=[alt.Tooltip("month:T", format="%b %Y"), alt.Tooltip("rate:Q", format=".1%", title="share"),
                 alt.Tooltip("mentions:Q", title="mentioning"), alt.Tooltip("reviews:Q", title="reviews")],
    )
    st.altair_chart((line + dots).properties(title=title, height=260), use_container_width=True)
    st.caption("Months with fewer than 30 reviews are left out of the line. Hover for counts.")


def topics_page() -> None:
    st.header("Complaint topics & trends")
    st.caption("Share of English reviews with at least one passage tagged with the complaint topic. "
               "Tagger: a sentence encoder fine-tuned on review sentences (praise is not counted), held-out micro F1 0.67 "
               "against Claude labels; "
               "read shares as relative signals.")
    products = get(f"{W}/products")
    cats = sorted({p["product_category"] for p in products})
    c = st.columns(4)
    cat = c[0].selectbox("Category", ["(all)"] + cats)
    prods = [p for p in products if cat == "(all)" or p["product_category"] == cat]
    names = {"(all)": None} | {f"{(p['product_name'] or p['product_id'])[:60]}": p["product_id"] for p in prods}
    pname = c[1].selectbox("Product", list(names))
    d_from = c[2].date_input("From", None)
    d_to = c[3].date_input("To", None)
    params = {k: v for k, v in {"category": None if cat == "(all)" else cat, "product_id": names[pname],
                                "date_from": d_from and d_from.isoformat(), "date_to": d_to and d_to.isoformat()}.items() if v}
    s = get(f"{W}/topics/summary", tuple(params.items()))
    if not s["topics"]:
        st.info("No tagged reviews in this scope.")
        return
    df = pd.DataFrame(s["topics"])
    bars = alt.Chart(df).mark_bar(color=SERIES_1, cornerRadiusEnd=4, height=14).encode(
        x=alt.X("rate:Q", title=f"share of {s['total_reviews']:,} reviews", axis=alt.Axis(format="%")),
        y=alt.Y("label:N", sort="-x", title=None),
        tooltip=[alt.Tooltip("label:N", title="topic"), alt.Tooltip("rate:Q", format=".1%", title="share"),
                 alt.Tooltip("reviews:Q", title="reviews")],
    )
    st.altair_chart(bars.properties(height=28 * len(df)), use_container_width=True)
    topic = st.selectbox("Trend for topic", df["topic"], format_func=lambda k: TOPICS[k])
    trend_chart(get(f"{W}/topics/{topic}/trend", tuple(params.items())), f"{TOPICS[topic]}: monthly share of reviews")


def launch_page() -> None:
    st.header("Launch Pulse")
    st.caption("A product's first days after launch versus normal: the other products in its category, each measured "
               "over its own first days. Two-sided Fisher exact tests with Benjamini–Hochberg; per-peer ranges shown.")
    cands = get(f"{W}/launch-pulse/candidates")
    by_label = {f"{c['category']} · {c['product_id']} · {c['early_reviews']} early reviews": c for c in
                sorted(cands, key=lambda c: -c["early_reviews"])}
    products = {p["product_id"]: p["product_name"] for p in get(f"{W}/products")}
    with st.form("pulse"):
        label = st.selectbox("Product", list(by_label), format_func=lambda k: f"{(products.get(by_label[k]['product_id']) or '')[:50]} · {k}")
        c1, c2 = st.columns(2)
        days = c1.number_input("Days after launch", 7, 365, 90)
        as_of = c2.date_input("Replay as of (optional)", None)
        go = st.form_submit_button("Build report", type="primary")
    if go:
        body = {"product_id": by_label[label]["product_id"], "days": int(days)} | ({"as_of": as_of.isoformat()} if as_of else {})
        st.session_state["pulse_report"] = post(f"{W}/launch-pulse", json=body)["report_id"]
    reports = get(f"{W}/launch-pulse")
    if not st.session_state.get("pulse_report") and reports:
        st.session_state["pulse_report"] = reports[0]["report_id"]
    if not st.session_state.get("pulse_report"):
        return
    r = get(f"{W}/launch-pulse/{st.session_state['pulse_report']}")
    sm = r["summary"]
    st.subheader(r["product_label"][:100])
    st.caption(f"{r['category']} · launch {r['launch_date']} (from {r['launch_date_source'].replace('_', ' ')}) · "
               f"first {r['days_covered']} days · report {r['report_id']}")
    c = st.columns(4)
    c[0].metric("Launch reviews", sm["launch_reviews"])
    c[1].metric("Launch rating", sm["launch_average_rating"],
                None if sm.get("peer_average_rating") is None or sm["launch_average_rating"] is None
                else round(sm["launch_average_rating"] - sm["peer_average_rating"], 2))
    c[2].metric("Peer products", sm["peer_products"])
    c[3].metric("Worse than normal", len(sm["worse_than_normal"]))
    if r["status"] == "insufficient_data":
        st.warning(f"Too few reviews to judge this launch (need {r['rules']['min_launch_reviews']}).")
    elif r["status"] == "no_baseline":
        st.warning(f"No baseline: only {sm['peer_products']} {r['category']} product(s) have ≥{r['rules']['min_peer_reviews']} reviews "
                   f"in their own first {r['days_covered']} days (need {r['rules']['min_peers']}). Launch figures only.")
    rows = []
    for m in r["metrics"]:
        if m["key"] != "negative_share" and not m["launch"]["count"] and m.get("verdict") in (None, "in_line"):
            continue
        p = m.get("peers") or {}
        rows.append({"Metric": m["label"], "Verdict": VERDICT.get(m.get("verdict"), "–"),
                     "Launch": m["launch"]["rate"], "Normal": p.get("rate"),
                     "Launch n": f"{m['launch']['count']}/{m['launch']['reviews']}",
                     "Normal n": f"{p['count']}/{p['reviews']}" if p else "–",
                     "Peer range": f"{pct(p['rate_min'])}–{pct(p['rate_max'])}" if p else "–",
                     "×": m.get("ratio"), "q": f"{m['q_value']:.2g}" if "q_value" in m else "–", "key": m["key"]})
    df = pd.DataFrame(rows)
    df["order"] = df["Verdict"].map({VERDICT["worse_than_normal"]: 0, VERDICT["better_than_normal"]: 1}).fillna(2)
    df = df.sort_values(["order", "Launch"], ascending=[True, False])
    if r["status"] == "ok":
        long = df.head(10).melt(id_vars=["Metric"], value_vars=["Launch", "Normal"], var_name="Group", value_name="share")
        chart = alt.Chart(long).mark_bar(cornerRadiusEnd=4, height=10).encode(
            y=alt.Y("Metric:N", sort=list(df.head(10)["Metric"]), title=None),
            yOffset="Group:N",
            x=alt.X("share:Q", axis=alt.Axis(format="%"), title="share of reviews"),
            color=alt.Color("Group:N", scale=alt.Scale(domain=["Launch", "Normal"], range=[SERIES_1, SERIES_2]),
                            legend=alt.Legend(orient="top", title=None)),
            tooltip=["Metric", "Group", alt.Tooltip("share:Q", format=".1%")],
        )
        st.altair_chart(chart.properties(height=36 * min(len(df), 10)), use_container_width=True)
    st.dataframe(df.drop(columns=["order", "key"]), hide_index=True, use_container_width=True,
                 column_config={"Launch": st.column_config.NumberColumn(format="percent"),
                                "Normal": st.column_config.NumberColumn(format="percent")})
    worse = [m for m in r["metrics"] if m.get("evidence")]
    for m in worse:
        st.subheader(f"Evidence · {m['label']}")
        show_reviews(m["evidence"], 4)
    if worse:
        if r.get("investigation_id"):
            st.button("Open investigation", on_click=open_investigation, args=(r["investigation_id"],))
        else:
            topic = st.selectbox("Investigate topic", [m["key"] for m in worse], format_func=lambda k: TOPICS[k])
            if st.button("Investigate with AI", type="primary", disabled=not LLM_ON):
                open_investigation(start_and_wait(f"{W}/launch-pulse/{r['report_id']}/investigate", {"topic": topic}))
                st.rerun()


def investigations_page() -> None:
    st.header("Investigations")
    with st.expander("Ask a new question", expanded=not st.session_state.get("investigation")):
        with st.form("ask"):
            q = st.text_area("Question", placeholder="Why are customers unhappy with countertop ice makers?")
            if st.form_submit_button("Investigate", type="primary", disabled=not LLM_ON) and q.strip():
                st.session_state["investigation"] = start_and_wait(f"{W}/investigations", {"question": q.strip()})
    items = get(f"{W}/investigations")
    if not items:
        st.info("No investigations yet.")
        return
    ids = [i["investigation_id"] for i in items]
    current = st.session_state.get("investigation")
    sel = st.selectbox("Investigation", ids, index=ids.index(current) if current in ids else 0,
                       format_func=lambda i: f"{i} · {next(x for x in items if x['investigation_id'] == i)['status']} · "
                                             f"{next(x for x in items if x['investigation_id'] == i)['question'][:90]}")
    st.session_state["investigation"] = sel
    d = call("GET", f"{W}/investigations/{sel}")
    st.subheader(d["question"])
    st.caption(f"status: **{d['status']}** · {d.get('model') or ''}")
    if d["status"] == "running":
        st.info("Still running. Refresh in a moment.")
        return
    if d["status"] == "failed":
        st.error(d.get("error") or "failed")
        return
    stats = d.get("stats") or {}
    if stats:
        st.caption(f"Scope: {stats['reviews_in_scope']:,} English reviews, {stats['products_in_scope']} products, "
                   f"{stats['date_first']} → {stats['date_last']}, avg {stats['average_rating']}★, 1–3★ share {pct(stats['negative_share'])}")
        base = stats.get("baseline")
        if base and base["reviews_in_scope"]:
            st.caption(f"Baseline: {base['reviews_in_scope']:,} English reviews, {base['products_in_scope']} products, "
                       f"{base['date_first']} → {base['date_last']}, avg {base['average_rating']}★, 1–3★ share {pct(base['negative_share'])}")
        elif base:
            st.caption("Baseline: no English reviews in the window before the scope.")
    a = d.get("analysis") or {}
    if a:
        st.markdown("#### Summary")
        st.write(a["summary"])
        st.markdown("#### Findings")
        for f in a["findings"]:
            st.markdown(f"- **[{f['confidence']}]** {f['statement']} ({', '.join(f['evidence'])})")
        st.markdown("#### Uncertainty")
        st.write(a["uncertainty"])
    v = d.get("verification") or {}
    removed = (v.get("removed") or []) + (v.get("removed_sentences") or [])
    if removed:
        with st.expander(f"Removed by verification ({len(removed)})"):
            for x in removed:
                st.write(f"✗ {x.get('statement') or x.get('sentence')} — {x.get('reason')}")
    pending = d.get("pending_approval")
    if pending:
        act = pending.get("action") or pending
        st.markdown("#### Proposed action — needs your decision")
        with st.container(border=True):
            st.markdown(f"**{act.get('title')}**  \n{act.get('description')}")
            st.caption(f"{act.get('department')} · priority {act.get('priority')} · next step: {act.get('next_step')}")
            with st.form("decide"):
                reviewer = st.text_input("Your name or email")
                notes = st.text_input("Notes (optional)")
                c1, c2 = st.columns(2)
                approve = c1.form_submit_button("Approve", type="primary")
                reject = c2.form_submit_button("Reject")
                if (approve or reject) and not reviewer.strip():
                    st.error("Enter your name to record the decision.")
                elif approve or reject:
                    out = post(f"{W}/investigations/{sel}/decision",
                               json={"decision": "approve" if approve else "reject", "reviewer": reviewer.strip(), "notes": notes or None})
                    st.success(f"Recorded: {out['status']} · action {out.get('action_id')}")
                    st.rerun()
    elif d.get("action_id"):
        st.info(f"Action {d['action_id']} — see the Actions page.")
    ev = d.get("evidence") or []
    if ev:
        st.markdown("#### Evidence")
        for e in ev:
            with st.container(border=True):
                st.caption(f"{e['label']} · {e.get('rating')}★ · {e.get('review_date', '')[:10]} · {e.get('product_name', '')[:60]}")
                st.write(e["excerpt"])


def actions_page() -> None:
    st.header("Actions")
    c1, c2 = st.columns([3, 1])
    statuses = c1.multiselect("Status", ["pending_approval", "approved", "assigned", "in_progress", "resolved", "rejected", "reopened"],
                              default=["pending_approval", "approved", "assigned", "in_progress", "reopened"])
    overdue = c2.toggle("Overdue only")
    params = (("status", ",".join(statuses)),) if statuses else ()
    acts = get(f"{W}/actions", params + ((("overdue", "true"),) if overdue else ()))
    if not acts:
        st.info("No actions match.")
        return
    df = pd.DataFrame(acts)
    picked = st.dataframe(
        df[["action_id", "title", "status", "priority", "department", "suggested_owner", "due_date"]],
        hide_index=True, on_select="rerun", selection_mode="single-row", use_container_width=True,
    )
    if not picked.selection.rows:
        st.caption("Select an action to update it.")
        return
    a = get(f"{W}/actions/{acts[picked.selection.rows[0]]['action_id']}")
    st.subheader(a["title"])
    st.write(a["description"])
    st.caption(f"status **{a['status']}** · {a['department']} · priority {a['priority']} · owner {a['suggested_owner'] or '—'} · "
               f"due {a['due_date'] or '—'} · from {a['investigation_id'] or '—'}")
    with st.form("update"):
        actor = st.text_input("Your name")
        c = st.columns(3)
        to = c[0].selectbox("Move to", ["(no change)"] + a["allowed_next"])
        owner = c[1].text_input("Owner", a["suggested_owner"] or "")
        due = c[2].date_input("Due date", date.fromisoformat(a["due_date"]) if a["due_date"] else None)
        notes = st.text_input("Notes")
        if st.form_submit_button("Save", type="primary"):
            if not actor.strip():
                st.error("Enter your name: every change is logged.")
            else:
                body = {"actor": actor.strip(), "notes": notes or None}
                if to != "(no change)":
                    body["to_status"] = to
                if owner != (a["suggested_owner"] or ""):
                    body["suggested_owner"] = owner
                if due and due.isoformat() != a["due_date"]:
                    body["due_date"] = due.isoformat()
                try:
                    post(f"{W}/actions/{a['action_id']}", json=body)
                    st.rerun()
                except RuntimeError as exc:
                    st.error(str(exc))
    st.markdown("#### Audit trail")
    st.dataframe(pd.DataFrame(a["history"]), hide_index=True, use_container_width=True)
    if a["evidence"]:
        st.markdown("#### Evidence")
        show_reviews(a["evidence"], 5)


def csv_import() -> None:
    st.caption("Required columns: review text, review date and a product id or name. Common column names are recognised "
               "(e.g. text/review/body, date/created_at, sku/asin, stars/rating). Existing reviews are never overwritten.")
    target = st.text_input("Workspace", ws, key="csv_ws")
    up = st.file_uploader("CSV file", type=["csv"])
    cat = st.text_input("Category for rows without one (optional)")
    if up and st.button("Import", type="primary"):
        with st.spinner("Importing, embedding and tagging…"):
            try:
                out = post(f"/workspaces/{target}/imports/csv", files={"file": (up.name, up.getvalue(), "text/csv")},
                           data={"default_category": cat} if cat else {})
            except RuntimeError as exc:
                st.error(str(exc))
                return
        st.success(f"{out['inserted']} new reviews, {out['skipped_existing']} already present, {out['rejected_count']} rejected, "
                   f"{out['products']} products, {out['topic_mentions']} topic mentions")
        st.json(out["column_map"], expanded=False)
        if out["rejected"]:
            st.dataframe(pd.DataFrame(out["rejected"]), hide_index=True)


def judgeme_import() -> None:
    if not LLM_ON:
        st.info("Turned off on the public demo, so nobody pastes a store's private token or reviews into a shared site.")
        return
    st.caption("Imports all reviews from your store's Judge.me account, including unpublished ones. Customer names, emails, "
               "phone numbers and IP addresses are not stored. Run it again to add new reviews. In Judge.me: "
               "Settings > Integrations > View API token.")
    with st.form("judgeme"):
        target = st.text_input("Workspace", ws, help="Use one workspace per customer")
        shop = st.text_input("Shop domain", placeholder="your-store.myshopify.com")
        token = st.text_input("Private API token", type="password", help="Used for this import only, never saved")
        c = st.columns(2)
        category = c[0].text_input("Product category", placeholder="e.g. fans",
                                   help="Applied to every product in this import. It cannot be changed by importing again.")
        brand = c[1].text_input("Brand (optional)")
        go = st.form_submit_button("Import from Judge.me", type="primary")
    if not go:
        return
    if not (target.strip() and shop.strip() and token.strip()):
        st.error("Enter the workspace, shop domain and private API token.")
        return
    with st.spinner("Reading reviews from Judge.me, then embedding and tagging…"):
        try:
            out = post(f"/workspaces/{target.strip()}/connectors/judgeme/sync", timeout=1800,
                       json={"shop_domain": shop, "api_token": token, "category": category or None, "brand": brand or None})
        except RuntimeError as exc:
            st.error(str(exc))
            return
    st.success(f"{out['inserted']} new reviews, {out['skipped_existing']} already present, {out['rejected_count']} skipped, "
               f"{out['products']} products, {out['topic_mentions']} topic mentions")
    if out["not_published"]:
        st.caption(f"{out['not_published']} of these reviews are not published on the store.")
    if out["non_english"]:
        st.caption(f"{out['non_english']} are not in English; alerts and investigations use English reviews only.")
    if out["rejected"]:
        st.dataframe(pd.DataFrame(out["rejected"]), hide_index=True)


def import_page() -> None:
    st.header("Import reviews")
    csv_tab, judgeme_tab = st.tabs(["CSV file", "Judge.me"])
    with csv_tab:
        csv_import()
    with judgeme_tab:
        judgeme_import()


try:
    {"Overview": overview, "Alerts": alerts_page, "Launch Pulse": launch_page, "Topics & trends": topics_page,
     "Investigations": investigations_page, "Actions": actions_page, "Import reviews": import_page}[page]()
except RuntimeError as exc:
    st.error(str(exc))
