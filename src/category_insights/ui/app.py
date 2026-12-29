"""Streamlit chat UI: the presentation layer over `agent.graph.run_turn`.

Runnable with `uv run streamlit run src/category_insights/ui/app.py`. The
chat itself talks to the agent layer only through `run_turn` — no
direct DB/Chroma/LLM calls. The category-list sidebar is the one other
thing this page reads, and it goes through `ListCategoriesCommand` (the
same Command class `mcp_server.server` exposes), never a raw repository
or SQL call, so the hexagonal boundary the rest of the system holds to
(see `docs/DESIGN.md`) still isn't crossed.

`st.cache_resource` (not `st.cache_data`) holds the `AdapterBundle` across
Streamlit's reruns: it wraps live DB/Chroma/LLM connections, which need to
survive a rerun unchanged, not be serialized into a data cache.
"""

from datetime import date

import pandas as pd
import streamlit as st
from langgraph.graph.state import CompiledStateGraph

from category_insights.agent.category_resolution import build_default_handlers
from category_insights.agent.conversation import ConversationManager
from category_insights.agent.dialogue import Session, Stage
from category_insights.agent.graph import AnswerResult, build_graph
from category_insights.agent.guidance import capabilities
from category_insights.bootstrap import AdapterBundle, build_adapters
from category_insights.domain.models import Category
from category_insights.mcp_server.tools import ListCategoriesCommand, ListCategoriesInput
from category_insights.metrics import get_metric
from category_insights.settings import ConfigurationError, Settings
from category_insights.ui.analysis_picker import analysis_picker


@st.cache_resource
def _load_runtime() -> tuple[AdapterBundle, CompiledStateGraph]:
    settings = Settings()
    adapters = build_adapters(settings)
    handlers = build_default_handlers(adapters.category_resolver_index)
    return adapters, build_graph(adapters, handlers, settings)


def _render_category_sidebar(adapters: AdapterBundle) -> list[Category]:
    """Lists every known category (and its aliases) — so a user knows what to ask about.

    This exists because "I asked about a category that isn't in the
    catalog and got a wrong/uncertain guess back" is a real, confusing
    failure mode of `agent.category_resolution` (see `docs/CHANGELOG.md`)
    — showing the actual catalog upfront is cheaper than every user
    discovering its edges by trial and error.
    """
    with st.sidebar:
        st.subheader("Known categories")
        categories = (
            ListCategoriesCommand(adapters.repository).execute(ListCategoriesInput()).categories
        )
        table = pd.DataFrame(
            {
                "Category": [category.name for category in categories],
                "Also known as": [", ".join(category.aliases) for category in categories],
            }
        )
        st.dataframe(table, hide_index=True, width="stretch")
        return categories


def _build_chart(result: AnswerResult) -> tuple[str, pd.DataFrame] | None:
    """Turn whichever structured data backs `result` into a `(chart kind, DataFrame)` pair.

    Mirrors `fetch_data_node`'s three branches (history / comparison /
    snapshot) one-for-one — exactly one of `result`'s structured fields
    is ever populated for a fetched answer, so this never has to pick
    between competing chart choices. `None` for a clarification, which
    has no numbers to chart at all.
    """
    if result.metric_series:
        columns = {
            get_metric(metric_key).display_name: {point.date: point.value for point in points}
            for metric_key, points in result.metric_series.items()
            if points
        }
        return ("line", pd.DataFrame(columns)) if columns else None

    if result.comparisons:
        rows = {}
        for comparison in result.comparisons:
            metric = get_metric(comparison.metric_key)
            period_a_label = comparison.period_a.label or str(comparison.period_a.start)
            period_b_label = comparison.period_b.label or str(comparison.period_b.start)
            rows[metric.display_name] = {
                period_a_label: comparison.value_a,
                period_b_label: comparison.value_b,
            }
        return ("bar", pd.DataFrame(rows).T) if rows else None

    if result.snapshot is not None and result.snapshot.metrics:
        values = {
            get_metric(key).display_name: value for key, value in result.snapshot.metrics.items()
        }
        return ("bar", pd.DataFrame({"Value": values}))

    return None


def _render_chart(kind: str, data: pd.DataFrame) -> None:
    if kind == "line":
        st.line_chart(data)
    else:
        st.bar_chart(data, stack=False)


def _category_actions() -> str | None:
    accept, change = st.columns(2)
    if accept.button("Confirm category", type="primary"):
        return "confirm"
    if change.button("Choose another category"):
        return "no"
    return None


def _controls(session: Session, revision: int) -> str | None:
    query = session.draft or session.active
    if query and query.category_mention and not session.pending:
        st.markdown(f"**{query.category_mention}** · {query.site_mention or 'US'}")
        metrics = ", ".join(get_metric(k).display_name for k in query.metric_keys)
        periods = [f"{p.start} – {p.end}" for p in (query.date_range, query.comparison_range) if p]
        st.caption(
            " · ".join([(query.analysis or "choose").title(), metrics or "All metrics", *periods])
        )
    if session.stage == Stage.KEEP:
        options = ["Keep settings", "Start fresh", "Cancel"]
    elif session.stage == Stage.SAME:
        options = ["Same category", "Different category", "Cancel"]
    elif session.stage == Stage.RESULTS:
        options = [
            label
            for label in ("Trends", "Compare", "Investigate", "Overview")
            if label.lower() != session.active.analysis
        ]
    else:
        options = (
            ["Cancel"]
            if session.stage != Stage.IDLE
            else ["Overview", "Trends", "Compare", "Investigate"]
        )
    action = st.pills("Next steps", options, key=f"next-{revision}", label_visibility="collapsed")
    with st.sidebar:
        navigation = ["New category", "Start over"]
        if session.active:
            navigation.insert(0, "Edit filters")
        if session.previous and session.stage == Stage.RESULTS:
            navigation.append("Go back")
        return st.pills("Conversation", navigation, key=f"nav-{revision}") or action


def main() -> None:
    st.set_page_config(page_title="Category Insights", page_icon="📊")
    st.title("Category Insights Agent")
    if not st.session_state.get("messages"):
        st.markdown(capabilities())
    else:
        with st.expander("What can I ask?"):
            st.markdown(capabilities())

    try:
        adapters, graph = _load_runtime()
    except ConfigurationError as error:
        st.error(str(error))
        st.stop()

    session = st.session_state.setdefault("conversation", Session())
    revision = st.session_state.setdefault("revision", 0)
    categories = _render_category_sidebar(adapters)
    messages = st.session_state.setdefault("messages", [])
    for message in messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message.get("chart") is not None:
                _render_chart(*message["chart"])

    navigation = _controls(session, revision)
    reply = prepared = None
    if session.stage == Stage.CONFIRM:
        reply = _category_actions()
    elif session.stage == Stage.OPTIONS and session.draft:
        prepared = analysis_picker(session.draft, revision)
    typed = st.chat_input("Ask a question or type ‘start over’")
    question = prepared.raw_question if prepared else (typed or reply or navigation)
    if not question:
        return
    manager = ConversationManager(graph, adapters.chat_model, categories, date.today())
    try:
        with st.spinner("Thinking..."):
            updated, result = manager.turn(session, question, prepared)
    except Exception:
        # Keep the last committed state and avoid printing provider payloads.
        st.error("The request failed. Your selection is unchanged. Try again or start over.")
        return
    messages.extend(
        [
            {"role": "user", "content": question, "help": result.showing_help},
            {
                "role": "assistant",
                "content": result.text,
                "chart": _build_chart(result),
                "help": result.showing_help,
            },
        ]
    )
    st.session_state.conversation = updated
    if not result.showing_help:
        st.session_state.revision += 1
    st.rerun()


if __name__ == "__main__":
    main()
