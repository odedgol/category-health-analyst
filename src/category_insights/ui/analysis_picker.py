"""Collect missing analysis options and build a typed query without a model call."""

from datetime import date, timedelta

import streamlit as st

from category_insights.agent.date_ranges import parse_known_phrase
from category_insights.domain.models import DateRange, QueryIntent
from category_insights.metrics import METRICS, get_metric
from category_insights.sites import SITES

_MODES = ["overview", "trends", "compare", "investigate"]


def _custom_range(label: str, initial: DateRange) -> DateRange | None:
    dates = st.date_input(label, (initial.start, initial.end))
    if len(dates) != 2:
        st.info("Pick both a start and end date.")
        return None
    return DateRange(start=dates[0], end=dates[1])


def _period(initial: DateRange | None, revision: int) -> DateRange | None:
    options = ["Last 7 days", "Last 30 days", "Last 90 days", "Custom dates"]
    choice = st.radio(
        "Period", options, key=f"period-{revision}", index=3 if initial else 0, horizontal=True
    )
    today = date.today()
    if choice != options[-1]:
        return parse_known_phrase(choice.lower(), today)
    return _custom_range("Dates", initial or DateRange(start=today - timedelta(days=6), end=today))


def _baseline(current: DateRange) -> DateRange | None:
    end = current.start - timedelta(days=1)
    prior = DateRange(start=end - (current.end - current.start), end=end)
    if st.checkbox("Choose comparison dates"):
        return _custom_range("Compare with", prior)
    st.caption(f"Previous period · {prior.start} to {prior.end}")
    return prior


def analysis_picker(plan: QueryIntent, revision: int) -> QueryIntent | None:
    modes = [plan.analysis] if plan.analysis in ("trends", "compare", "investigate") else _MODES
    mode = (
        modes[0]
        if len(modes) == 1
        else st.radio(
            "Analysis", modes, key=f"analysis-{revision}", format_func=str.title, horizontal=True
        )
    )
    markets = [s.name for s in SITES]
    site = st.selectbox(
        "Market", markets, key=f"market-{revision}", index=markets.index(plan.site_mention)
    )
    metrics = st.multiselect(
        "Metrics",
        [m.key for m in METRICS],
        default=plan.metric_keys,
        key=f"metrics-{revision}",
        format_func=lambda k: get_metric(k).display_name,
        placeholder="All metrics",
    )
    current = baseline = None
    if mode in ("trends", "compare", "investigate"):
        current = _period(plan.date_range or plan.comparison_range, revision)
        if current and mode == "compare":
            baseline = _baseline(current)
    if mode == "investigate":
        st.caption("Review metric changes and available notes for the selected period.")
    ready = mode not in ("trends", "compare", "investigate") or (
        current and (mode != "compare" or baseline)
    )
    if not st.button("Run analysis", type="primary", disabled=not ready):
        return None
    names = ", ".join(get_metric(k).display_name for k in metrics) or "All metrics"
    summary = f"{mode.title()} · {plan.category_mention} · {site} · {names}"
    if current:
        summary += f" · {current.start} to {current.end}"
    if baseline:
        summary += f" vs {baseline.start} to {baseline.end}"
    return QueryIntent(
        analysis=mode,
        category_mention=plan.category_mention,
        site_mention=site,
        metric_keys=metrics,
        date_range=current,
        comparison_range=baseline,
        raw_question=summary,
        wants_explanation=mode == "investigate",
    )
