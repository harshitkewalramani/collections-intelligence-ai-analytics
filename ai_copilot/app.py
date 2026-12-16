"""Collections Intelligence Streamlit application.

    streamlit run ai_copilot/app.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

from collections_ai import agent, analysis, data, graph, llm, semantic, quality  # noqa: E402
from collections_ai.semantic import Period, format_value  # noqa: E402

RESULTS_DIR = Path(__file__).resolve().parent / "eval" / "results"
MONTHS = {f"{Period.month(2026, m).label}": m for m in range(1, 8)}


@st.cache_resource
def copilot() -> agent.Copilot:
    try:
        provider = llm.from_env()
    except llm.LLMError as exc:
        st.warning(f"LLM disabled: {exc}")
        provider = None
    return agent.Copilot(provider)


@st.cache_resource
def knowledge_graph():
    return copilot().knowledge_graph()


def cursor():
    return copilot().con.cursor()


@st.cache_data
def monthly(metric_id: str) -> pd.Series:
    """Values for the complete months, January to July."""
    reg, con = semantic.registry(), cursor()
    return pd.Series({f"2026-{m:02d}": reg.value(con, metric_id, Period.month(2026, m)) for m in range(1, 8)},
                     name=reg.get(metric_id)["name"])


def month_picker() -> tuple[Period, Period]:
    left, right = st.columns(2)
    a = left.selectbox("From", list(MONTHS), index=1)
    b = right.selectbox("To", list(MONTHS), index=2)
    return Period.month(2026, MONTHS[a]), Period.month(2026, MONTHS[b])


# ---------------------------------------------------------------- pages
def overview() -> None:
    st.header("Executive overview")
    reg, con = semantic.registry(), cursor()
    month = st.selectbox("Month", list(MONTHS), index=2)
    number = MONTHS[month]
    current = Period.month(2026, number)
    previous = Period.month(2026, number - 1) if number > 1 else None
    cards = ["gross_recovery", "gross_recovery_per_day", "attributed_recovery", "targeted_accounts",
             "contact_rate", "payment_conversion"]
    for column, metric_id in zip(st.columns(3) + st.columns(3), cards):
        metric = reg.get(metric_id)
        value = reg.value(con, metric_id, current)
        delta = None
        if previous:
            before = reg.value(con, metric_id, previous)
            delta = (f"{(value - before) * 100:+.2f} percentage points vs {previous.label}"
                     if metric["unit"] == "ratio" else f"{value / before - 1:+.2%} relative vs {previous.label}")
        label = "Attributed recovery" if metric_id == "attributed_recovery" else metric["name"]
        column.metric(label, format_value(value, metric["unit"]), delta, help=metric["description"])

    st.subheader("Gross and attributed recovery (INR crore)")
    trends = pd.concat([monthly("gross_recovery"), monthly("attributed_recovery")], axis=1) / 1e7
    trends.columns = ["Gross recovery", "Attributed recovery"]
    st.line_chart(trends)
    st.caption("Months differ in length; check recovery per day before reading a rise as improvement. "
               "Attribution means targeting preceded payment, not that it caused it. August is partial and not plotted.")
    st.subheader("Reach and efficiency")
    left, right = st.columns(2)
    left.caption("Reach: targeted accounts")
    left.bar_chart(monthly("targeted_accounts"))
    right.caption("Efficiency: recovery per targeted account (targeted cohort only, INR)")
    right.bar_chart(monthly("cohort_recovery_per_targeted_account"))

    st.subheader("Campaign channel reach")
    rows = [reg.calculate(con, m, current, "campaign_channel").records() for m in ("targeted_accounts", "payment_conversion")]
    table = pd.DataFrame(rows[0]).rename(columns={"value": "targeted accounts"}).merge(
        pd.DataFrame(rows[1])[["campaign_channel", "value"]].rename(columns={"value": "paid in same month"}),
        on="campaign_channel")
    st.dataframe(table.style.format({"paid in same month": "{:.2%}"}), hide_index=True)
    st.caption(quality.campaign_window_caption(quality.campaign_window(con)))
    st.warning("Data quality limits: borrower_id and agent_id are unreliable; there is no cost data and no control group.")


def ask() -> None:
    st.header("Ask your data")
    bot = copilot()
    st.caption(f"Configured provider: {bot.provider.name + chr(44) + chr(32) + bot.provider.model if bot.provider else agent.MODE_DETERMINISTIC}")
    examples = ["Why did recovery increase between February and March?", "What is our conversion?",
                "Should management approve the proposed rollout?", "Who is the best agent?",
                "Gross recovery by loan type in March"]
    for example in examples:
        if st.button(example, width="stretch"):
            st.session_state["question"] = example
    st.session_state.setdefault("question", st.query_params.get("q", ""))
    question = st.text_input("Question", key="question", help="Use aggregate business questions and omit personal or confidential details.")
    if not question:
        return
    with st.spinner("Calculating and checking evidence"):
        answer = bot.ask(question)
    box = {"answered": st.success, "clarify": st.info, "abstain": st.warning, "refused": st.error, "error": st.error}
    box[answer.status](answer.text.replace("$", "\\$"))
    st.caption(f"Response execution mode: {answer.mode}")
    if answer.needs_human_review:
        st.info("Human review required before acting on this.")
    for warning in answer.warnings:
        st.caption(f"Limitation: {warning}")
    rows = answer.data
    if rows and answer.route in ("metric", "sql", "graph", "llm_tools"):
        frame = pd.DataFrame(rows)
        st.dataframe(frame, hide_index=True)
        if answer.route == "metric" and len(frame) > 1 and "value" in frame:
            st.bar_chart(frame.set_index(frame.columns[0])["value"])
    for sql in answer.sql:
        with st.expander("Executed SQL"):
            st.code(sql, language="sql")
    if answer.citations:
        st.markdown("**Evidence**")
        for citation in answer.citations:
            st.markdown(f"- {citation}")
    if answer.evidence:
        with st.expander("Supporting analysis"):
            st.json(answer.evidence)
    with st.expander(f"Tool trace ({len(answer.trace)} calls, route: {answer.route})"):
        st.json(answer.trace)
        st.json(answer.usage)


def graph_explorer() -> None:
    st.header("Knowledge graph explorer")
    g = knowledge_graph()
    stats = graph.statistics(g)
    left, right = st.columns(2)
    left.dataframe(pd.DataFrame(stats["nodes"].items(), columns=["entity", "nodes"]), hide_index=True)
    right.dataframe(pd.DataFrame(stats["edges"].items(), columns=["relationship", "edges"]), hide_index=True)

    kind = st.selectbox("Entity type", graph.NODE_TYPES, index=graph.NODE_TYPES.index("Metric"))
    keys = sorted(d["key"] for _, d in g.nodes(data=True) if d["kind"] == kind)
    if len(keys) > 200:
        key = st.text_input(f"{kind} id", value=keys[0]).strip().upper()
    else:
        key = st.selectbox(kind, keys)
    chosen = st.multiselect("Relationships (empty = all)", list(graph.RELATIONSHIPS))
    limit = st.slider("Maximum nodes", 5, 60, 25)
    center = graph.node(kind, key)
    if center not in g:
        st.error(f"{kind} {key} is not in the graph.")
        return
    sub = graph.subgraph(g, center, limit, set(chosen) or None)

    def quote(text: str) -> str:
        return '"' + str(text).replace("\\", "").replace('"', "'") + '"'

    lines = ["digraph {", "rankdir=LR; node [shape=box, style=rounded, fontsize=10]; edge [fontsize=8];"]
    for name, attrs in sub.nodes(data=True):
        extra = ", style=\"rounded,filled\", fillcolor=\"#ffe8a3\"" if name == center else ""
        lines.append(f"{quote(name)} [label={quote(attrs['kind'] + ': ' + attrs['key'])}{extra}];")
    lines += [f"{quote(u)} -> {quote(v)} [label={quote(d['rel'])}];" for u, v, d in sub.edges(data=True)]
    st.graphviz_chart("\n".join(lines + ["}"]))
    st.caption(f"Showing {sub.number_of_nodes()} nodes (capped). Identifiers are recorded values, not confirmed people.")
    st.subheader("Node properties")
    st.json(dict(g.nodes[center]))
    with st.expander("Ontology"):
        st.dataframe(pd.DataFrame([{"relationship": r, "from": s, "to": d, "meaning": m}
                                   for r, (s, d, m) in graph.RELATIONSHIPS.items()]), hide_index=True)
    st.subheader("Graph queries")
    query = st.selectbox("Query", ["identifier_conflicts", "multi_agent_accounts", "campaign_call_match"])
    st.json(getattr(graph, query)(g))
    neo4j_panel(g)


def neo4j_panel(g) -> None:
    """Optional: compare a local Neo4j copy (loaded with scripts/neo4j_sync.py) with the in-memory graph."""
    st.subheader("Local Neo4j (optional)")
    st.caption("Reads counts from a loopback Neo4j instance configured in the ignored .local/neo4j_runtime.json "
               "or NEO4J_* variables. Nothing is written from this page.")
    if not st.button("Check local Neo4j"):
        return
    from collections_ai import neo4j_io

    try:
        driver = neo4j_io.configured_driver()
        try:
            report = neo4j_io.consistency(driver, g)
        finally:
            driver.close()
    except Exception as exc:  # noqa: BLE001  (optional integration: report, do not fail the page)
        st.info(f"Local Neo4j is not configured or not reachable ({type(exc).__name__}). "
                "See docs/INTEGRATION_SETUP.md.")
        return
    (st.success if report["matches"] else st.warning)(
        "Neo4j node and relationship counts match the NetworkX graph." if report["matches"]
        else "Neo4j counts differ from the NetworkX graph. Re-run scripts/neo4j_sync.py --load.")
    rows = [{"type": k, "networkx": v, "neo4j": report["nodes"].get(k)} for k, v in report["expected"]["nodes"].items()]
    rows += [{"type": k, "networkx": v, "neo4j": report["edges"].get(k)} for k, v in report["expected"]["edges"].items()]
    st.dataframe(pd.DataFrame(rows), hide_index=True)


def root_cause_page() -> None:
    st.header("Root cause analysis")
    a, b = month_picker()
    if a == b:
        st.info("Choose two different months.")
        return
    reg, con = semantic.registry(), cursor()
    metric_id = st.selectbox("Metric", list(reg.metrics), format_func=lambda m: reg.get(m)["name"])
    change = analysis.compare(con, metric_id, a, b)
    unit = change["unit"]
    st.metric(f"{reg.get(metric_id)['name']}, {b.label}", format_value(change["value_b"], unit),
              None if change["pct_change"] is None else f"{change['pct_change']:+.2%} vs {a.label}")

    result = analysis.root_cause(con, a, b)
    st.subheader("Gross recovery: findings")
    for finding in result["findings"]:
        st.markdown(f"- **{finding['type'].title()}:** {finding['text']}".replace("$", "\\$"))
    st.subheader("Decomposition of the change (INR)")
    st.dataframe(pd.DataFrame(result["decompositions"])[["name", "volume_effect", "rate_effect"]]
                 .style.format({"volume_effect": "{:,.2f}", "rate_effect": "{:,.2f}"}), hide_index=True)
    st.subheader("Segment contributions")
    for dimension, rows in result["segments"].items():
        st.caption(dimension)
        st.bar_chart(pd.DataFrame(rows).set_index("segment")["change"])
    st.subheader("Reach and overlap")
    funnel = analysis.funnel(con, b)
    st.dataframe(pd.DataFrame([(k, v) for k, v in funnel.items() if isinstance(v, int)],
                              columns=["stage", "accounts"]), hide_index=True)
    st.caption(funnel["warning"])
    st.subheader("Account and campaign segments")
    dimension = st.selectbox("Segment by", ["loan_type", "risk_segment", "campaign_channel", "recommended_channel"])
    segments = analysis.segmentation(con, b, dimension)
    st.dataframe(pd.DataFrame(segments["rows"]).style.format({"same_month_payment_conversion": "{:.2%}"}), hide_index=True)
    st.caption(segments["limitations"])
    st.info(result["recommendation"])
    for caveat in result["caveats"]:
        st.caption(caveat)
    st.download_button("Download insight report (Markdown)", analysis.insights_markdown(con, a, b),
                       file_name="collections_ai_insights.md")


def metric_dictionary() -> None:
    st.header("Semantic metric dictionary")
    reg = semantic.registry()
    term = st.text_input("Search").lower()
    matches = [m for m, metric in reg.metrics.items() if not term or term in json.dumps(metric).lower() + m]
    if not matches:
        st.info(f"No governed metric matches '{term}'. Clear the search to see all {len(reg.metrics)} metrics.")
    for metric_id, metric in reg.metrics.items():
        if metric_id not in matches:
            continue
        with st.expander(f"{metric['name']} ({metric_id})"):
            st.write(metric["description"])
            for label, field in (("Formula", "formula"), ("Grain", "grain"), ("Numerator", "numerator"),
                                 ("Denominator", "denominator"), ("Attribution", "attribution"),
                                 ("Includes", "includes"), ("Excludes", "excludes"), ("Time", "time_requirements"),
                                 ("Limitations", "limitations"), ("Validation", "validation")):
                st.markdown(f"**{label}:** {metric.get(field) or 'none'}")
            st.markdown(f"**Sources:** {', '.join(metric['sources'])} | **Dimensions:** "
                        f"{', '.join(reg.supported_dimensions(metric_id)) or 'none'}")
            st.code(metric["sql"], language="sql")


def evaluation() -> None:
    st.header("AI evaluation")
    reports = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(RESULTS_DIR.glob("*.json"))}
    reports = {name: report for name, report in reports.items()
               if "summary" in report and "records" in report and "model" in report}
    if not reports:
        st.caption("Synthetic evaluation benchmark has not yet been generated.")
        return
    st.dataframe(pd.DataFrame([{
        "run": name, "model": r["model"] or "none (rules)", "passed": r["summary"]["passed"],
        "total": r["summary"]["total"], "criteria pass rate": f"{r['summary']['passed'] / r['summary']['total']:.0%}",
        "mean s": r["summary"]["mean_seconds"], "p95 s": r["summary"]["p95_seconds"],
        "cost USD": r["summary"]["cost_usd"], "run at": r["run_at"]} for name, r in reports.items()]), hide_index=True)
    st.info("Same-author synthetic cases; inspected runs are diagnostic. Passes cover numeric, status and source checks, not complete semantic entailment or live-provider accuracy.")
    name = st.selectbox("Inspect run", list(reports), index=len(reports) - 1)
    st.dataframe(pd.DataFrame([{"category": c, "passed": p, "total": t}
                               for c, (p, t) in reports[name]["summary"]["by_category"].items()]), hide_index=True)
    outcomes = pd.DataFrame([{"category": c, "passed": p, "failed": t - p}
                             for c, (p, t) in reports[name]["summary"]["by_category"].items()])
    st.bar_chart(outcomes.set_index("category"))
    st.subheader("Failures")
    failed = [r for r in reports[name]["records"] if not r["passed"]]
    if not failed:
        st.write("None in this run.")
    for record in failed:
        with st.expander(f"{record['id']}: {record['question']}"):
            st.write(record["failures"])
            st.text(record["answer"])


def governance() -> None:
    st.header("Data quality and governance")
    con = cursor()
    st.subheader("Reconciliation and quarantine counts")
    st.dataframe(con.execute("SELECT * FROM reconciliation").df(), hide_index=True)
    st.subheader("Entity conflicts")
    g = knowledge_graph()
    st.json(graph.identifier_conflicts(g) | graph.multi_agent_accounts(g) | graph.campaign_call_match(g))
    st.subheader("Known issues and affected tables")
    st.dataframe(pd.DataFrame([{"issue": k, "description": d, "tables": ", ".join(t)}
                               for k, (d, t) in graph.DATA_QUALITY_ISSUES.items()]), hide_index=True)
    st.subheader("Metric lineage")
    metric_id = st.selectbox("Metric", list(semantic.registry().metrics))
    st.json(graph.metric_lineage(g, metric_id)["lineage"])
    st.subheader("Synthetic data limitations")
    audit = data.config.DOCS_DIR / "AUDIT_FINDINGS.md"
    st.markdown(audit.read_text(encoding="utf-8").replace("$", "\\$"))


PAGES = {"Executive overview": overview, "Ask your data": ask, "Knowledge graph": graph_explorer,
         "Root cause analysis": root_cause_page, "Metric dictionary": metric_dictionary,
         "AI evaluation": evaluation, "Data quality and governance": governance}


def main() -> None:
    st.set_page_config(page_title="Collections Intelligence", layout="wide")
    st.sidebar.title("Collections Intelligence")
    synthetic = data.is_synthetic()
    if synthetic:
        st.sidebar.caption("Collections analytics copilot, 1 Jan to 8 Aug 2026.")
        st.sidebar.caption("Powered by independently generated synthetic demonstration data.")
    else:
        st.sidebar.caption("Collections analytics copilot. Local analytical data, 1 Jan to 8 Aug 2026. Only process data you are authorized to use.")
    # ?page=... and ?q=... make a view linkable (used for documentation screenshots).
    requested = st.query_params.get("page")
    page = st.sidebar.radio("Page", list(PAGES), index=list(PAGES).index(requested) if requested in PAGES else 0)
    if not data.config.DB_PATH.exists():
        st.error("Database missing. Collections Intelligence never downloads data. For the synthetic demo run "
                 "python ai_copilot/scripts/make_demo_data.py and start the app with COLLECTIONS_DEMO=1. "
                 "For an authorized compatible package, place it at data/release.zip (or extract it "
                 "to data/release/) and run python ai_copilot/scripts/setup_data.py. See ai_copilot/README.md.")
        return
    PAGES[page]()

main()
