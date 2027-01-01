"""CXPilot web app (Streamlit). Talks to the CXPilot API only; it never touches the database.

    uvicorn backend.api.main:app --port 8000
    streamlit run frontend/streamlit_app.py

Settings: CXPILOT_API_URL (default http://localhost:8000), CXPILOT_API_KEY, CXPILOT_WORKSPACE (default demo).
"""

from __future__ import annotations

import html
import os
import re
import time
from datetime import date
from pathlib import Path

import altair as alt
import httpx
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")  # same file as the API; real environment variables win
API_URL = os.environ.get("CXPILOT_API_URL", "http://localhost:8000").rstrip("/")
API_KEY = os.environ.get("CXPILOT_API_KEY")
ASSETS = Path(__file__).parent / "assets"
# DESIGN.md: green is "normal", orange-red is a complaint or an alert and nothing else.
NORMAL, PROBLEM, INK_MUTED = "#0A7355", "#B8391A", "#4B5C55"
VERDICT = {"worse_than_normal": "Worse than normal", "better_than_normal": "Better than normal", "in_line": "About normal"}
STATUS = {"awaiting_approval": "Needs your decision", "pending_approval": "Needs your decision", "in_progress": "In progress",
          "insufficient_evidence": "Not enough evidence", "ok": "Done"}

st.set_page_config(page_title="CXPilot", page_icon=str(ASSETS / "icon.svg"), layout="wide")
st.html(f"<style>{(ASSETS / 'app.css').read_text(encoding='utf-8')}</style>")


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


# ------------------------------------------------------------------ words and small pieces


def label(status: str) -> str:
    return STATUS.get(status, status.replace("_", " ").capitalize())


def md(text) -> str:
    """Data shown inside Markdown: marketplace titles and AI text can contain Markdown characters."""
    return re.sub(r"([\\`*_{}\[\]<>#$|~:])", r"\\\1", str(text or ""))


def short(name: str | None, limit: int = 48) -> str:
    """Marketplace titles are long lists of features; the first part is the product."""
    name = (name or "Unnamed product").strip()
    head = re.split(r",| - | – |\(|\|", name)[0].strip()
    name = head if len(head) >= 12 else name
    return name if len(name) <= limit else name[:limit].rsplit(" ", 1)[0].rstrip(" ,-") + "…"


def day(iso: str | None) -> str:
    if not iso:
        return "–"
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {d:%b %Y}"


def months(first: str, end: str) -> str:
    """The months in [first, end), e.g. 'Jan to Mar 2023'."""
    a, b = pd.Timestamp(first[:10]), pd.Timestamp(end[:10]) - pd.Timedelta(days=1)
    return f"{a:%b %Y} to {b:%b %Y}" if a.year != b.year else f"{a:%b} to {b:%b %Y}"


def draw(chart: alt.Chart | alt.LayerChart) -> None:
    st.altair_chart(chart.configure(background="transparent"), width="stretch")


def times(ratio: float | None) -> str:
    return "new" if not ratio else f"{ratio:.1f}× usual"


def scope(a: dict, limit: int = 48) -> str:
    return short(a["scope_label"], limit) if a["scope_type"] == "product" else f"All {a['scope_label']}"


def page_title(title: str, lead: str) -> None:
    st.title(title, anchor=False)
    st.markdown(f":gray[{lead}]")


def review_card(rating, when: str | None, text: str, product: str | None = None, tag: str | None = None, translated: bool = False) -> str:
    stars = "" if rating is None else (f'<span class="cx-stars" role="img" aria-label="{rating:.0f} out of 5 stars">'
                                       f'{"★" * int(rating)}<i>{"★" * (5 - int(rating))}</i></span>')
    bits = [f"<b>{html.escape(tag)}</b>" if tag else "", stars, day(when), html.escape(short(product)) if product else "",
            "Found by translation" if translated else ""]
    return f'<article class="cx-review"><p class="cx-meta">{"".join(f"<span>{b}</span>" for b in bits if b)}</p><p>{html.escape(text)}</p></article>'


def show_reviews(reviews: list[dict], limit: int = 8, product: bool = True) -> None:
    cards = []
    for r in reviews[:limit]:
        text = r["review_text_clean"]
        cards.append(review_card(r.get("rating"), r["review_date"], text[:600] + ("…" if len(text) > 600 else ""),
                                 r.get("product_name") if product else None, translated=r.get("translated", False)))
    if cards:
        st.html(f'<div class="cx-reviews">{"".join(cards)}</div>')
    else:
        st.caption("No reviews are stored as evidence here.")


# ------------------------------------------------------------------ sidebar

workspaces = [w["workspace_id"] for w in get("/workspaces")]
HEALTH = get("/health")
LLM_ON = HEALTH.get("llm_enabled", True)  # off without an LLM key: no new LLM calls
PUBLIC_DEMO = HEALTH.get("public_demo", not LLM_ON)  # shared site without a login: never ask for real data
default_ws = os.environ.get("CXPILOT_WORKSPACE", "demo")
st.logo(str(ASSETS / "logo.svg"), size="large", icon_image=str(ASSETS / "icon.svg"))
with st.sidebar:
    ws = st.selectbox("Workspace", workspaces or [default_ws],
                      index=(workspaces.index(default_ws) if default_ws in workspaces else 0),
                      help="Each brand's reviews are kept in their own workspace")
    if ws == "demo" and workspaces:
        st.caption("Demo data: Amazon Reviews 2023 (McAuley Lab), for research only. It ends in 2023.")
    if PUBLIC_DEMO:
        st.caption("Public demo: you can read everything and try a decision. "
                   + ("" if LLM_ON else "New AI investigations are off. ") + "Changes are cleared when the app restarts.")
    elif not LLM_ON:
        st.caption("AI investigations are off. To turn them on, add a key to .env (see .env.example).")

W = f"/workspaces/{ws}"
TOPICS = {t["key"]: t["label"] for t in get("/topics")}


def start_and_wait(path: str, body: dict | None = None) -> str:
    out = post(path, json=body or {})
    inv = out["investigation_id"]
    with st.spinner("Reading the reviews and checking the evidence. This can take a minute…"):
        for _ in range(120):
            d = call("GET", f"{W}/investigations/{inv}")
            if d["status"] != "running":
                break
            time.sleep(2)
    get.clear()
    return inv


def open_investigation(inv: str) -> None:
    st.session_state["investigation"] = inv
    st.switch_page(PAGES["investigations"])


# ------------------------------------------------------------------ alerts


def period_chart(a: dict) -> None:
    """The alert's own comparison: four earlier quarters against the last three months."""
    points = get(f"{W}/topics/{a['topic']}/trend", (
        ("product_id" if a["scope_type"] == "product" else "category", a["scope_id"]),
        ("date_from", a["baseline_from"]), ("date_to", a["as_of"])))
    if not points:
        return
    df = pd.DataFrame(points)
    df["month"] = pd.to_datetime(df["month"].str[:10])
    start = pd.Timestamp(a["baseline_from"][:10])
    df["bin"] = ((df["month"].dt.year - start.year) * 12 + df["month"].dt.month - start.month) // 3
    df = df[df["month"] < pd.Timestamp(a["as_of"][:10])].groupby("bin", as_index=False)[["mentions", "reviews"]].sum()
    df = df[df["reviews"] > 0]
    first = [start + pd.DateOffset(months=3 * int(b)) for b in df["bin"]]
    last = [f + pd.DateOffset(months=2) for f in first]
    df["period"] = [f"{f:%b}–{e:%b}|" + (f"{e:%Y}" if f.year == e.year else f"{f:%Y}–{e:%y}") for f, e in zip(first, last)]
    df["rate"] = df["mentions"] / df["reviews"]
    df["kind"] = ["Now" if f >= pd.Timestamp(a["recent_from"][:10]) else "Earlier" for f in first]
    df["text"] = df["rate"].map(pct)
    x = alt.X("period:N", sort=list(df["period"]), title=None, axis=alt.Axis(labelAngle=0, labelLimit=140, ticks=False, domainColor="#D3DCD7",
              labelExpr="split(datum.label, '|')"))
    y = alt.Y("rate:Q", axis=None, scale=alt.Scale(domain=[0, max(df["rate"].max() * 1.2, 0.01)]))
    base = alt.Chart(df)
    bars = base.mark_bar(size=44, cornerRadiusEnd=4).encode(
        x=x, y=y, color=alt.Color("kind:N", legend=None, scale=alt.Scale(domain=["Earlier", "Now"], range=[NORMAL, PROBLEM])),
        tooltip=[alt.Tooltip("rate:Q", format=".1%", title="share"),
                 alt.Tooltip("mentions:Q", title="complaints"), alt.Tooltip("reviews:Q", title="reviews")])
    text = base.mark_text(dy=-10, fontSize=14, color="#0B1714").encode(x=x, y=y, text="text:N")
    draw((bars + text).properties(height=230))


def alert_summary(a: dict) -> None:
    st.markdown(f"### {md(a['topic_label'])}\n{md(scope(a, 80))}")
    st.markdown(f":red-badge[:material/trending_up: {times(a['rate_ratio'])}] &nbsp;"
                f"**{a['recent_mentions']} of {a['recent_reviews']:,}** reviews mentioned this in {months(a['recent_from'], a['as_of'])}. "
                f"That is {pct(a['recent_rate'])}, against {pct(a['baseline_rate'])} in the year before.")


def overview() -> None:
    o = get(f"{W}/overview")
    page_title("Overview", f"{o['reviews']:,} reviews of {o['products']} products, {day(o['reviews_first'])} to {day(o['reviews_last'])}")
    with st.container(key="stats"):
        c = st.columns(4)
        c[0].metric("Open alerts", o["alerts_open"], border=True)
        c[1].metric("To decide", o["investigations_awaiting_approval"], border=True)
        c[2].metric("Actions under way", o["actions_open"], border=True)
        c[3].metric("Overdue actions", o["actions_overdue"], border=True)

    alerts = get(f"{W}/alerts", (("status", "open"),))
    if alerts:  # the last year of runs, most extra complaints first
        newest = pd.Timestamp(max(a["as_of"] for a in alerts)[:10])
        alerts = [a for a in alerts if pd.Timestamp(a["as_of"][:10]) > newest - pd.DateOffset(years=1)]
        alerts.sort(key=lambda a: a["recent_mentions"] - a["baseline_rate"] * a["recent_reviews"], reverse=True)
    pending = get(f"{W}/investigations", (("status", "awaiting_approval"),))

    left, right = st.columns([7, 5], gap="medium")
    with left, st.container(border=True, key="panel_top"):
        st.markdown(":gray[Biggest recent rise]")
        if alerts:
            alert_summary(alerts[0])
            period_chart(alerts[0])
            if st.button("Read the reviews", type="primary", key="top"):
                st.session_state["alert"] = alerts[0]["alert_id"]
                st.switch_page(PAGES["alerts"])
            show_reviews(get(f"{W}/alerts/{alerts[0]['alert_id']}")["evidence"], 3, product=alerts[0]["scope_type"] != "product")
        else:
            st.markdown("No open alerts. Import reviews, then run a check on the Alerts page.")
    with right:
        with st.container(border=True, key="panel_decide"):
            st.subheader("Waiting for your decision", anchor=False)
            if not pending:
                st.markdown(":gray[Nothing right now. Proposed fixes appear here for you to approve or reject.]")
            for i in pending[:4]:
                st.markdown(md(question_title(i["question"])))
                if st.button("Review and decide", key=f"rv-{i['investigation_id']}"):
                    open_investigation(i["investigation_id"])
        if alerts[1:]:
            with st.container(border=True, key="panel_next"):
                st.subheader("Next biggest rises", anchor=False)
                for a in alerts[1:6]:
                    with st.container(key=f"row_{a['alert_id']}", horizontal=True, vertical_alignment="center"):
                        st.markdown(f"**{md(a['topic_label'])}**  \n:gray[{md(scope(a, 40))}]  \n"
                                    f":red[{pct(a['recent_rate'])}] :gray[from {pct(a['baseline_rate'])}]")
                        if st.button("Open", key=f"al-{a['alert_id']}", help=f"{a['topic_label']}: {scope(a)}"):
                            st.session_state["alert"] = a["alert_id"]
                            st.switch_page(PAGES["alerts"])
                st.caption("Alerts from the last 12 months of data, ordered by complaints above the usual level.")


def alerts_page() -> None:
    page_title("Alerts", "Complaints that make up a clearly larger share of reviews than they did in the year before.")
    wanted = st.session_state.pop("alert", None)
    if wanted:
        st.session_state["alert_open"] = wanted
        st.session_state["alert_status"] = "all"
    with st.container(horizontal=True, vertical_alignment="bottom", horizontal_alignment="distribute"):
        status = st.segmented_control("Show", ["open", "investigating", "dismissed", "resolved", "all"], format_func=str.capitalize,
                                      key="alert_status", default=None if "alert_status" in st.session_state else "open")
        with st.popover("Check for new alerts", icon=":material/refresh:"):
            with st.form("run", border=False):
                as_of = st.date_input("Look at the three months before", date(2022, 7, 1),
                                      help="Use the first day of a month. The demo data ends in 2023.")
                if st.form_submit_button("Run check", type="primary"):
                    r = post(f"{W}/alerts/run", json={"as_of": as_of.isoformat()})
                    st.success(f"{len(r['new_alerts'])} new, {len(r['continuing'])} still going. {r['pairs_tested']} combinations "
                               f"checked; {r['pairs_insufficient_data']} products or categories had too few reviews.")
    alerts = get(f"{W}/alerts", () if status in (None, "all") else (("status", status),))
    if not alerts:
        st.info("No alerts with this status.")
        return
    ids = [a["alert_id"] for a in alerts]
    table = pd.DataFrame({
        "Problem": [a["topic_label"] for a in alerts], "Product": [scope(a) for a in alerts],
        "Now": [a["recent_rate"] * 100 for a in alerts], "Usual": [a["baseline_rate"] * 100 for a in alerts],
        "Found": [f"{pd.Timestamp(a['as_of'][:10]):%Y-%m}" for a in alerts]})
    left, right = st.columns([7, 5], gap="medium")
    opened = st.session_state.get("alert_open")
    start = ids.index(opened) if opened in ids else 0
    with left:
        picked = st.dataframe(
            table, hide_index=True, on_select="rerun", selection_mode="single-row-required", height=min(620, 40 * len(alerts) + 42), row_height=40,
            selection_default={"selection": {"rows": [start]}}, key=f"alerts-{status}-{opened}", alt="Alerts. Select a row to see its evidence.",
            column_config={"Problem": st.column_config.TextColumn(width=195), "Product": st.column_config.TextColumn(width=180),
                           "Now": st.column_config.NumberColumn(format="%.1f%%", width=62),
                           "Usual": st.column_config.NumberColumn(format="%.1f%%", width=62),
                           "Found": st.column_config.TextColumn(width=74)})
        st.caption(f"{len(alerts)} alert{'s' if len(alerts) != 1 else ''}. Select a row to see the reviews behind it.")
    rows = picked.selection.rows
    a = get(f"{W}/alerts/{ids[rows[0] if rows else start]}")
    with right, st.container(border=True, key="panel_alert"):
        alert_summary(a)
        period_chart(a)
        with st.container(horizontal=True):
            if a["investigation_id"]:
                if st.button("Open investigation", type="primary"):
                    open_investigation(a["investigation_id"])
            elif st.button("Investigate with AI", type="primary", disabled=not LLM_ON,
                           help=None if LLM_ON else "AI investigations are turned off here"):
                open_investigation(start_and_wait(f"{W}/alerts/{a['alert_id']}/investigate"))
            if a["status"] == "open" and st.button("Dismiss"):
                post(f"{W}/alerts/{a['alert_id']}/status", json={"status": "dismissed"})
                st.rerun()
        with st.expander("How sure is this?"):
            st.markdown(f"The rise was tested against chance: p={a['p_value']:.2g}, or q={a['q_value']:.2g} after correcting for the "
                        f"{a['tests_in_run']} comparisons in the same run (one-sided Fisher exact test, Benjamini–Hochberg). "
                        f"Usual level: {a['baseline_mentions']} of {a['baseline_reviews']:,} reviews.")
            last = a.get("last_significant_as_of")
            if last and last > a["as_of"]:
                st.markdown(f"It was still raised in later checks, up to {pd.Timestamp(last[:10]):%B %Y}.")
            st.caption(f"Alert {a['alert_id']} · {label(a['status'])}")
    st.subheader("What customers wrote", anchor=False)
    show_reviews(a["evidence"], product=a["scope_type"] != "product")


# ------------------------------------------------------------------ topics


def trend_chart(points: list[dict]) -> None:
    if not points:
        st.info("No reviews match these filters.")
        return
    df = pd.DataFrame(points)
    df["month"] = pd.to_datetime(df["month"])
    df["share"] = df["rate"].where(df["reviews"] >= 30)
    if df["share"].notna().sum() < 2:
        st.info("Too few reviews a month to draw a trend. It needs at least 30 reviews in a month.")
        return
    df = df[df["month"] >= df.loc[df["share"].notna(), "month"].min()]
    base = alt.Chart(df).encode(x=alt.X("month:T", title=None, axis=alt.Axis(grid=False, tickCount=8)))
    y = alt.Y("share:Q", title=None, axis=alt.Axis(format=".0%", tickCount=4), scale=alt.Scale(zero=True))
    line = base.mark_line(color=NORMAL, strokeWidth=2).encode(y=y)
    hover = alt.selection_point(on="pointerover", nearest=True, fields=["month"], empty=False)
    dots = base.mark_circle(color=NORMAL, size=80, stroke="#fff", strokeWidth=2).encode(
        y=y, opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("month:T", format="%b %Y"), alt.Tooltip("rate:Q", format=".1%", title="share"),
                 alt.Tooltip("mentions:Q", title="complaints"), alt.Tooltip("reviews:Q", title="reviews")],
    ).add_params(hover)
    draw((line + dots).properties(height=300))
    st.caption("Share of each month's reviews. Months with fewer than 30 reviews are left out.")


def topics_page() -> None:
    page_title("Topics & trends", "What customers complain about most, and how that has changed over time.")
    products = get(f"{W}/products")
    cats = sorted({p["product_category"] for p in products})
    c = st.columns(4)
    cat = c[0].selectbox("Category", [None] + cats, format_func=lambda x: "All categories" if x is None else x.replace("_", " ").capitalize())
    names = {p["product_id"]: p["product_name"] for p in products if cat is None or p["product_category"] == cat}
    pid = c[1].selectbox("Product", [None] + sorted(names, key=lambda k: names[k] or ""),
                         format_func=lambda k: "All products" if k is None else short(names[k], 60))
    d_from = c[2].date_input("From", None)
    d_to = c[3].date_input("To", None)
    params = {k: v for k, v in {"category": cat, "product_id": pid,
                                "date_from": d_from and d_from.isoformat(), "date_to": d_to and d_to.isoformat()}.items() if v}
    s = get(f"{W}/topics/summary", tuple(params.items()))
    if not s["topics"]:
        st.info("No complaints were found in these reviews. Try a wider date range or another product.")
        return
    df = pd.DataFrame(s["topics"]).sort_values("rate", ascending=False)
    df["text"] = df["rate"].map(pct)
    left, right = st.columns(2, gap="medium")
    with left, st.container(border=True, key="panel_topics"):
        st.subheader("Most common complaints", anchor=False)
        st.caption(f"Share of {s['total_reviews']:,} analysed reviews. One review can mention several.")
        y = alt.Y("label:N", sort=list(df["label"]), title=None, axis=alt.Axis(labelLimit=260, ticks=False, domain=False, labelFontSize=13, labelPadding=8))
        x = alt.X("rate:Q", axis=None, scale=alt.Scale(domain=[0, df["rate"].max() * 1.18]))
        base = alt.Chart(df)
        bars = base.mark_bar(color=NORMAL, cornerRadiusEnd=4, height=12).encode(
            x=x, y=y, tooltip=[alt.Tooltip("label:N", title="complaint"), alt.Tooltip("rate:Q", format=".1%", title="share"),
                               alt.Tooltip("reviews:Q", title="reviews")])
        text = base.mark_text(align="left", dx=6, fontSize=13, color=INK_MUTED).encode(x=x, y=y, text="text:N")
        draw((bars + text).properties(height=27 * len(df)))
    with right, st.container(border=True, key="panel_trend"):
        st.subheader("Change over time", anchor=False)
        topic = st.selectbox("Complaint", df["topic"], format_func=lambda k: TOPICS[k])
        trend_chart(get(f"{W}/topics/{topic}/trend", tuple(params.items())))
    with st.expander("How complaints are counted"):
        st.markdown("A language model trained on review sentences marks each complaint; praise is not counted. It is good but not perfect "
                    "(micro F1 0.67 on held-out reviews, against Claude labels), so use the shares to compare, not as exact counts.")


# ------------------------------------------------------------------ launches


def launch_page() -> None:
    page_title("Launch Pulse", "How a new product's first weeks compare with the first weeks of similar products.")
    reports = get(f"{W}/launch-pulse")
    ids = [r["report_id"] for r in reports]
    by_id = {r["report_id"]: r for r in reports}
    if "pulse_new" in st.session_state:  # set before the selectbox is drawn
        st.session_state["pulse_report"] = st.session_state.pop("pulse_new")
    if st.session_state.get("pulse_report") not in ids:
        st.session_state.pop("pulse_report", None)
    with st.container(horizontal=True, vertical_alignment="bottom"):
        rid = st.selectbox("Report", ids, key="pulse_report", placeholder="No reports yet",
                           format_func=lambda i: f"{short(by_id[i]['product_label'])}, first {by_id[i]['days_covered']} days")
        with st.popover("New report", icon=":material/add:"):
            cands = sorted(get(f"{W}/launch-pulse/candidates"), key=lambda c: -c["early_reviews"])
            names = {p["product_id"]: p["product_name"] for p in get(f"{W}/products")}
            with st.form("pulse", border=False):
                pick = st.selectbox("Product", cands, format_func=lambda c: f"{short(names.get(c['product_id']))} ({c['early_reviews']} early reviews)")
                days = st.number_input("Days after launch", 7, 365, 90)
                as_of = st.date_input("Only use reviews up to (optional)", None)
                if st.form_submit_button("Build report", type="primary") and pick:
                    body = {"product_id": pick["product_id"], "days": int(days)} | ({"as_of": as_of.isoformat()} if as_of else {})
                    st.session_state["pulse_new"] = post(f"{W}/launch-pulse", json=body)["report_id"]
                    st.rerun()
    if not rid:
        st.info("Build a report to see how a launch went.")
        return
    r = get(f"{W}/launch-pulse/{rid}")
    sm = r["summary"]
    worse = [m for m in r["metrics"] if m.get("verdict") == "worse_than_normal"]
    st.header(short(r["product_label"], 90), anchor=False)
    if r["status"] == "insufficient_data":
        st.warning(f"Too few reviews to judge this launch: {sm['launch_reviews']} so far, and it needs {r['rules']['min_launch_reviews']}.")
    elif r["status"] == "no_baseline":
        st.warning(f"There is nothing to compare with yet: {sm['peer_products']} similar product(s) have enough early reviews, "
                   f"and it needs {r['rules']['min_peers']}. Only this launch's own numbers are shown.")
    elif worse:
        st.markdown(f":red-badge[:material/trending_up: {len(worse)} worse than normal] &nbsp;"
                    f"{md(', '.join(m['label'] for m in worse))}")
    else:
        st.markdown(":green-badge[:material/check: Nothing worse than normal] &nbsp;No complaint was clearly more common than at similar launches.")
    with st.container(key="stats"):
        c = st.columns(4)
        peer, own = sm.get("peer_average_rating"), sm["launch_average_rating"]
        c[0].metric("Average rating", "–" if own is None else f"{own:.2f}", border=True,
                    delta=None if peer is None or own is None else f"{own - peer:+.2f} vs similar")
        c[1].metric("Reviews in this period", f"{sm['launch_reviews']:,}", border=True)
        c[2].metric("Launched", f"{pd.Timestamp(r['launch_date']):%b %Y}", border=True,
                    help=f"{day(r['launch_date'])}, taken from the {r['launch_date_source'].replace('_', ' ')}. Covers the first {r['days_covered']} days.")
        c[3].metric("Similar products", sm["peer_products"], border=True)
    rows = []
    for m in r["metrics"]:
        if m["key"] != "negative_share" and not m["launch"]["count"] and m.get("verdict") in (None, "in_line"):
            continue
        p = m.get("peers") or {}
        rows.append({"Complaint": m["label"], "Result": VERDICT.get(m.get("verdict"), "–"),
                     "This launch": m["launch"]["rate"], "Normal": p.get("rate"),
                     "Range": f"{pct(p['rate_min'])} to {pct(p['rate_max'])}" if p else "–",
                     "This launch, reviews": f"{m['launch']['count']} of {m['launch']['reviews']}",
                     "Normal, reviews": f"{p['count']} of {p['reviews']}" if p else "–",
                     "Ratio": m.get("ratio"), "q": f"{m['q_value']:.2g}" if "q_value" in m else "–"})
    df = pd.DataFrame(rows)
    df["order"] = df["Result"].map({VERDICT["worse_than_normal"]: 0, VERDICT["better_than_normal"]: 1}).fillna(2)
    df = df.sort_values(["order", "This launch"], ascending=[True, False])
    if r["status"] == "ok":
        with st.container(border=True, key="panel_launch"):
            st.subheader("This launch against normal", anchor=False)
            st.html(f'<p class="cx-key"><span><i style="background:{NORMAL}"></i>This launch</span>'
                    + (f'<span><i style="background:{PROBLEM}"></i>This launch, worse than normal</span>' if worse else "")
                    + '<span><i class="tick"></i>Normal for similar launches</span></p>')
            top = df.head(10).assign(name=lambda d: d["Complaint"], own=lambda d: d["This launch"])
            y = alt.Y("name:N", sort=list(top["name"]), title=None, axis=alt.Axis(labelLimit=260, ticks=False, domain=False, labelFontSize=13, labelPadding=8))
            x = lambda f: alt.X(f, title="share of reviews", axis=alt.Axis(format=".0%", tickCount=6))  # noqa: E731
            tip = [alt.Tooltip("name:N", title="complaint"), alt.Tooltip("own:Q", format=".1%", title="this launch"),
                   alt.Tooltip("Normal:Q", format=".1%", title="normal"), alt.Tooltip("Range:N", title="range"), alt.Tooltip("Result:N", title="result")]
            bars = alt.Chart(top).mark_bar(height=12, cornerRadiusEnd=4).encode(
                x=x("own:Q"), y=y, tooltip=tip,
                color=alt.condition(alt.datum.Result == VERDICT["worse_than_normal"], alt.value(PROBLEM), alt.value(NORMAL)))
            ticks = alt.Chart(top).mark_tick(thickness=3, size=22, color="#0B1714").encode(x=x("Normal:Q"), y=y, tooltip=tip)
            draw((bars + ticks).properties(height=34 * len(top) + 40))
    share = lambda help=None: st.column_config.NumberColumn(format="percent", help=help)  # noqa: E731
    with st.expander("All the numbers", expanded=r["status"] != "ok"):
        st.dataframe(df.drop(columns=["order"]), hide_index=True, width="stretch",
                     column_config={"This launch": share(), "Normal": share("All similar products together, each over its own first days"),
                                    "Range": st.column_config.TextColumn(help="Lowest and highest among similar products"),
                                    "q": st.column_config.TextColumn(help="Chance the gap is noise, corrected for the number of comparisons "
                                                                          "(two-sided Fisher exact test, Benjamini–Hochberg)")})
    proof = [m for m in r["metrics"] if m.get("evidence")]
    if proof:
        if r.get("investigation_id"):
            if st.button("Open investigation", type="primary"):
                open_investigation(r["investigation_id"])
        else:
            with st.container(horizontal=True, vertical_alignment="bottom"):
                topic = st.selectbox("Complaint to investigate", [m["key"] for m in proof], format_func=lambda k: TOPICS[k])
                if st.button("Investigate with AI", type="primary", disabled=not LLM_ON, help=None if LLM_ON else "AI investigations are turned off here"):
                    open_investigation(start_and_wait(f"{W}/launch-pulse/{r['report_id']}/investigate", {"topic": topic}))
    for m in proof:
        st.subheader(f"What customers wrote: {m['label'].lower()}", anchor=False)
        show_reviews(m["evidence"], 4, product=False)


# ------------------------------------------------------------------ investigations


def question_title(q: str, limit: int = 110) -> str:
    """Questions written by CXPilot carry a definition in brackets and a full marketplace title."""
    m = re.match(r"(In the first \d+ days after launch, w|W)hat are customers reporting about '(.+?)' \(.*?\) for (.+?)"
                 r"(?: between (.+?) and (.+?))?, and what might explain (?:it|the increase)\?$", q, re.S)
    if m:
        when = "first weeks after launch" if len(m.group(1)) > 1 else f"{m.group(4)} to {m.group(5)}" if m.group(4) else ""
        return f"{m.group(2).capitalize()}: {short(m.group(3))}" + (f" ({when})" if when else "")
    return q if len(q) <= limit else q[:limit].rsplit(" ", 1)[0] + "…"


def window_facts(name: str, s: dict) -> str:
    return (f"**{name}**  \n{s['reviews_in_scope']:,} analysed reviews, {day(s['date_first'])} to {day(s['date_last'])}  \n"
            f"Average {s['average_rating']}★, {pct(s['negative_share'])} gave 1 to 3 stars")


def decision_panel(sel: str, act: dict) -> None:
    with st.container(border=True, key="panel_decision"):
        st.markdown(":red-badge[Needs your decision]")
        st.markdown(f"### {md(act.get('title'))}\n{md(act.get('description'))}")
        st.markdown(f"**First step:** {md(act.get('next_step'))}")
        st.caption(f"For {md(act.get('department'))} · {md(act.get('priority'))} priority")
        with st.form("decide", border=False):
            reviewer = st.text_input("Your name")
            notes = st.text_input("Notes (optional)")
            with st.container(horizontal=True):
                approve = st.form_submit_button("Approve", type="primary")
                reject = st.form_submit_button("Reject")
            if (approve or reject) and not reviewer.strip():
                st.error("Enter your name so the decision can be recorded.")
            elif approve or reject:
                post(f"{W}/investigations/{sel}/decision",
                     json={"decision": "approve" if approve else "reject", "reviewer": reviewer.strip(), "notes": notes or None})
                st.session_state["flash"] = "Approved. It is now on the Actions page." if approve else "Rejected, and recorded."
                st.rerun()


def ask_form() -> None:
    with st.form("ask", border=False):
        q = st.text_area("Your question", placeholder="Why are customers unhappy with countertop ice makers?")
        if st.form_submit_button("Investigate", type="primary"):
            if q.strip():
                open_investigation(start_and_wait(f"{W}/investigations", {"question": q.strip()}))
            st.error("Type a question first.")


def investigations_page() -> None:
    page_title("Investigations", "What the reviews say about a problem, with the evidence, and a fix for you to approve or reject.")
    if flash := st.session_state.pop("flash", None):
        st.success(flash)
    items = sorted(get(f"{W}/investigations"), key=lambda i: i["status"] != "awaiting_approval")  # decisions first
    by_id = {i["investigation_id"]: i for i in items}
    ids = list(by_id)
    if st.session_state.get("investigation") not in ids:
        st.session_state["investigation"] = ids[0] if ids else None
    with st.container(horizontal=True, vertical_alignment="bottom"):
        if ids:
            sel = st.selectbox("Investigation", ids, index=ids.index(st.session_state["investigation"]),
                               format_func=lambda i: f"{label(by_id[i]['status'])}: {question_title(by_id[i]['question'], 90)}")
            st.session_state["investigation"] = sel
        if LLM_ON:
            with st.popover("Ask a question", icon=":material/add:"):
                ask_form()
    if not ids:
        st.info("No investigations yet. Start one from an alert" + (", or ask a question." if LLM_ON else "."))
        return
    with st.spinner("Opening the investigation…"):  # slow once after a restart, while the models load
        d = call("GET", f"{W}/investigations/{sel}")
    st.header(question_title(d["question"], 200), anchor=False)
    if d["status"] == "running":
        st.info("Still running. Refresh in a moment.")
        return
    if d["status"] == "failed":
        st.error(d.get("error") or "This investigation failed.")
        return
    a, v, stats = d.get("analysis") or {}, d.get("verification") or {}, d.get("stats") or {}
    left, right = st.columns([7, 5], gap="medium")
    with right:
        if pending := d.get("pending_approval"):
            decision_panel(sel, pending.get("action") or pending)
        elif d.get("action_id"):
            with st.container(border=True, key="panel_done"):
                st.subheader("Decision made", anchor=False)
                st.markdown(":gray[The proposed fix is on the Actions page.]")
                if st.button("Open actions"):
                    st.switch_page(PAGES["actions"])
        if stats:
            with st.container(border=True, key="panel_scope"):
                st.subheader("What was read", anchor=False)
                st.markdown(window_facts("This period", stats))
                base = stats.get("baseline")
                if base and base["reviews_in_scope"]:
                    st.markdown(window_facts("Before", base))
                elif base:
                    st.markdown("**Before**  \nNo analysed reviews in the earlier period.")
        with st.expander("Details"):
            st.markdown(md(d["question"]))
            st.caption(f"{sel} · {label(d['status'])}" + (f" · written by {d['model']}" if d.get("model") else ""))
            removed = (v.get("removed") or []) + (v.get("removed_sentences") or [])
            if removed:
                st.markdown(f"**Removed because the reviews did not support it ({len(removed)})**")
                for x in removed:
                    st.markdown(f"- {md(x.get('statement') or x.get('sentence'))}  \n  :gray[{md(x.get('reason'))}]")
    with left:
        if a:
            st.subheader("Summary", anchor=False)
            st.markdown(md(a["summary"]))
            st.subheader("Findings", anchor=False)
            st.html('<ol class="cx-findings">' + "".join(
                f'<li><p>{html.escape(f["statement"])}</p><p class="cx-meta"><span>{html.escape(f["confidence"].capitalize())} confidence</span>'
                f'<span>Reviews {html.escape(", ".join(f["evidence"]))}</span></p></li>' for f in a["findings"]) + "</ol>")
            st.subheader("What we can't tell", anchor=False)
            st.markdown(md(a["uncertainty"]))
        elif d["status"] == "insufficient_evidence":
            st.info("The reviews did not contain enough evidence to answer this.")
    if ev := d.get("evidence"):
        st.subheader("Reviews used", anchor=False)
        st.html('<div class="cx-reviews">' + "".join(
            review_card(e.get("rating"), e.get("review_date"), e["excerpt"], e.get("product_name"), e["label"], e.get("translated", False)) for e in ev) + "</div>")


# ------------------------------------------------------------------ actions

OPEN = ["pending_approval", "approved", "assigned", "in_progress", "reopened"]


def actions_page() -> None:
    page_title("Actions", "Fixes to follow through, who owns them and when they are due.")
    views = {"To do": OPEN, "Resolved": ["resolved"], "Rejected": ["rejected"], "All": []}
    with st.container(horizontal=True, vertical_alignment="bottom", gap="medium"):
        view = st.segmented_control("Show", list(views), default="To do") or "All"
        overdue = st.toggle("Overdue only")
    acts = get(f"{W}/actions", ((("status", ",".join(views[view])),) if views[view] else ()) + ((("overdue", "true"),) if overdue else ()))
    if not acts:
        st.info("Nothing here. Approve a proposed fix on the Investigations page and it will appear as an action.")
        return
    table = pd.DataFrame({"Action": [a["title"] for a in acts], "Status": [label(a["status"]) for a in acts],
                          "Priority": [(a["priority"] or "–").capitalize() for a in acts], "Team": [a["department"] or "–" for a in acts],
                          "Owner": [a["suggested_owner"] or "Nobody yet" for a in acts], "Due": [day(a["due_date"]) for a in acts]})
    picked = st.dataframe(table, hide_index=True, on_select="rerun", selection_mode="single-row-required", row_height=40, width="stretch",
                          selection_default={"selection": {"rows": [0]}}, key=f"actions-{view}-{overdue}", alt="Actions. Select a row to update it.",
                          column_config={"Action": st.column_config.TextColumn(width="large")})
    st.caption("Select a row to see and update it.")
    a = get(f"{W}/actions/{acts[picked.selection.rows[0] if picked.selection.rows else 0]['action_id']}")
    left, right = st.columns([7, 5], gap="medium")
    with left:
        st.header(a["title"], anchor=False)
        st.markdown(md(a["description"]))
        if a["next_step"]:
            st.markdown(f"**First step:** {md(a['next_step'])}")
        st.subheader("History", anchor=False)
        for h in a["history"]:
            what = label(h["to_status"]) if h["event_type"] != "proposed" and h.get("to_status") and h["to_status"] != h.get("from_status") else label(h["event_type"])
            who = "CXPilot" if h["actor"].startswith("cxpilot") else h["actor"]
            note = f"  \n{md(h['notes'])}" if h.get("notes") and h["notes"] != a["description"] else ""
            st.markdown(f"**{md(what)}** :gray[by {md(who)}, {day(h.get('created_at'))}]{note}")
    with right, st.container(border=True, key="panel_action"):
        if not a["allowed_next"]:  # its investigation waits for a decision
            st.markdown(":red-badge[Needs your decision]")
            st.markdown("Read the evidence, then approve or reject this fix on its investigation.")
            if st.button("Review and decide", type="primary"):
                open_investigation(a["investigation_id"])
        else:
            st.subheader("Update", anchor=False)
            with st.form("update", border=False):
                actor = st.text_input("Your name")
                to = st.selectbox("Status", [None] + a["allowed_next"],
                                  format_func=lambda s: f"{label(a['status'])} (no change)" if s is None else label(s))
                owner = st.text_input("Owner", a["suggested_owner"] or "")
                due = st.date_input("Due date", date.fromisoformat(a["due_date"]) if a["due_date"] else None)
                notes = st.text_input("Notes (optional)")
                if st.form_submit_button("Save", type="primary"):
                    if not actor.strip():
                        st.error("Enter your name: every change is logged.")
                    else:
                        body = {"actor": actor.strip(), "notes": notes or None}
                        if to:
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
            if a["investigation_id"] and st.button("Open investigation"):
                open_investigation(a["investigation_id"])
    if a["evidence"]:
        st.subheader("What customers wrote", anchor=False)
        show_reviews(a["evidence"], 6)


# ------------------------------------------------------------------ import


def language_note(out: dict) -> None:
    """Reviews that are stored but never analysed must not go unnoticed."""
    if out.get("translated"):
        st.caption(f"Reviews in Hindi, or Hindi mixed with English: {out['translated']}. A machine translated them to find their complaints. "
                   "You always see the customer's own words.")
    missed = out.get("not_analysed", out.get("non_english"))  # the second is what an older API sends
    if missed:
        st.warning(f"**Not analysed: {missed}.** These reviews are stored, but they are in a language CXPilot can't read "
                   "or too short to tell. Their complaints are not in any number or alert.")


def csv_import() -> None:
    if PUBLIC_DEMO:
        st.warning("This demo is public, so anyone can see what you upload. Please don't use real customer reviews here.")
    st.markdown("Your file needs the **review text**, the **review date** and a **product name or id**. A star rating helps. "
                "Usual column names such as body, created_at, sku or stars are recognised.")
    target = st.text_input("Workspace", ws, key="csv_ws")
    up = st.file_uploader("CSV file", type=["csv"])
    cat = st.text_input("Product category (optional)", help="Used for rows that don't name one")
    if up and st.button("Import", type="primary"):
        with st.spinner("Importing the reviews and finding complaints…"):
            try:
                out = post(f"/workspaces/{target}/imports/csv", files={"file": (up.name, up.getvalue(), "text/csv")}, timeout=1800,
                           data={"default_category": cat} if cat else {})
            except RuntimeError as exc:
                st.error(str(exc))
                return
        st.success(f"{out['inserted']} new reviews, {out['skipped_existing']} already present, {out['rejected_count']} rejected, "
                   f"{out['products']} products, {out['topic_mentions']} complaints found")
        language_note(out)
        with st.expander("How your columns were read"):
            st.json(out["column_map"])
        if out["rejected"]:
            st.dataframe(pd.DataFrame(out["rejected"]), hide_index=True)


def judgeme_import() -> None:
    if PUBLIC_DEMO:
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
    with st.spinner("Reading reviews from Judge.me and finding complaints…"):
        try:
            out = post(f"/workspaces/{target.strip()}/connectors/judgeme/sync", timeout=1800,
                       json={"shop_domain": shop, "api_token": token, "category": category or None, "brand": brand or None})
        except RuntimeError as exc:
            st.error(str(exc))
            return
    st.success(f"{out['inserted']} new reviews, {out['skipped_existing']} already present, {out['rejected_count']} skipped, "
               f"{out['products']} products, {out['topic_mentions']} complaints found")
    if out["not_published"]:
        st.caption(f"{out['not_published']} of these reviews are not published on the store.")
    language_note(out)
    if out["rejected"]:
        st.dataframe(pd.DataFrame(out["rejected"]), hide_index=True)


def import_page() -> None:
    page_title("Import reviews", "Add reviews from a file or from your Judge.me account. Importing twice never creates duplicates.")
    csv_tab, judgeme_tab = st.tabs(["CSV file", "Judge.me"])
    with csv_tab, st.container(key="narrow_csv"):
        csv_import()
    with judgeme_tab, st.container(key="narrow_judgeme"):
        judgeme_import()


PAGES = {
    "overview": st.Page(overview, title="Overview", icon=":material/dashboard:", url_path="overview", default=True),
    "alerts": st.Page(alerts_page, title="Alerts", icon=":material/notifications:", url_path="alerts"),
    "topics": st.Page(topics_page, title="Topics & trends", icon=":material/show_chart:", url_path="topics"),
    "launches": st.Page(launch_page, title="Launch Pulse", icon=":material/rocket_launch:", url_path="launches"),
    "investigations": st.Page(investigations_page, title="Investigations", icon=":material/search:", url_path="investigations"),
    "actions": st.Page(actions_page, title="Actions", icon=":material/task_alt:", url_path="actions"),
    "import": st.Page(import_page, title="Import reviews", icon=":material/upload:", url_path="import"),
}
current = st.navigation(list(PAGES.values()))
try:
    if workspaces or current == PAGES["import"]:
        current.run()
    else:
        page_title("No reviews yet", "Import your own reviews, or load the invented sample data from a terminal:")
        st.code("python scripts/load_synthetic.py", language="bash")
        st.page_link(PAGES["import"], label="Import reviews")
except RuntimeError as exc:
    st.error(str(exc))
