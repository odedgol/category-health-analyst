"""Expose the full agent and six direct tools through the MCP SDK.

The high-level ask_category_insights tool shares the Streamlit UI's
answer_question entry point. The six direct tools remain available to
clients that already know the exact structured operation they need.
The agent calls Command classes in-process, never its own MCP transport.
"""

from datetime import date
from typing import Literal

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, Field

from category_insights.agent.category_resolution import build_default_handlers
from category_insights.agent.graph import HISTORY_MESSAGE_LIMIT, answer_question
from category_insights.bootstrap import build_adapters
from category_insights.domain.models import CategorySnapshot, MetricPoint, PeriodComparison
from category_insights.mcp_server.tools import (
    CompareMetricPeriodsCommand,
    CompareMetricPeriodsInput,
    CompareMetricPeriodsOutput,
    GetCategorySnapshotCommand,
    GetCategorySnapshotInput,
    GetCategorySnapshotOutput,
    GetMetricHistoryCommand,
    GetMetricHistoryInput,
    GetMetricHistoryOutput,
    ListCategoriesCommand,
    ListCategoriesInput,
    ListCategoriesOutput,
    ListMetricsCommand,
    ListMetricsInput,
    ListMetricsOutput,
    SearchCategoryNotesCommand,
    SearchCategoryNotesInput,
    SearchCategoryNotesOutput,
)
from category_insights.settings import Settings


class ConversationMessage(BaseModel):
    """A previous user or assistant message, oldest first."""

    role: Literal["user", "assistant"]
    content: str


class AskCategoryInsightsOutput(BaseModel):
    """The same answer and supporting data returned by the Streamlit agent."""

    text: str
    clarification_required: bool
    metric_series: dict[str, list[MetricPoint]] = Field(default_factory=dict)
    comparisons: list[PeriodComparison] = Field(default_factory=list)
    snapshot: CategorySnapshot | None = None


def build_server(settings: Settings | None = None) -> MCPServer:
    """Construct the MCP server with one full-agent tool and six direct tools."""
    settings = settings or Settings()
    adapters = build_adapters(settings)
    category_handlers = build_default_handlers(adapters.category_resolver_index)

    list_categories_command = ListCategoriesCommand(adapters.repository)
    list_metrics_command = ListMetricsCommand()
    get_metric_history_command = GetMetricHistoryCommand(adapters.repository)
    compare_metric_periods_command = CompareMetricPeriodsCommand(adapters.repository)
    get_category_snapshot_command = GetCategorySnapshotCommand(adapters.repository)
    search_category_notes_command = SearchCategoryNotesCommand(adapters.note_retriever)

    server = MCPServer(
        name="category-insights",
        instructions=(
            "For natural-language category-health questions, use ask_category_insights "
            "first. It runs the same full agent as the Streamlit UI. If clarification "
            "is required, ask the user and resend their reply with prior messages in "
            "history. The six other tools provide direct structured operations for "
            "callers who already know the required IDs, metrics and dates. "
            "Category IDs come from list_categories; metric tools take site_id "
            "(0=US, 2=Canada, 3=UK, 15=Australia, 77=Germany)."
        ),
    )

    @server.tool()
    def ask_category_insights(
        question: str, history: list[ConversationMessage] | None = None
    ) -> AskCategoryInsightsOutput:
        """Answer a natural-language question using the full Category Insights agent.

        Pass preceding user/assistant messages, oldest first, when following up.
        If clarification_required is true, relay the question to the user and
        call again with their reply and the updated history. No history is stored
        globally by the MCP server.
        """
        turns = [
            (message.role, message.content)
            for message in (history or [])[-HISTORY_MESSAGE_LIMIT:]
        ]
        result = answer_question(question, adapters, category_handlers, settings, history=turns)
        return AskCategoryInsightsOutput(
            text=result.text,
            clarification_required=result.clarification_required,
            metric_series=result.metric_series,
            comparisons=result.comparisons,
            snapshot=result.snapshot,
        )

    @server.tool()
    def list_categories() -> ListCategoriesOutput:
        """List every category, with its id, display name, and aliases."""
        return list_categories_command.execute(ListCategoriesInput())

    @server.tool()
    def list_metrics() -> ListMetricsOutput:
        """List every tracked metric: its key, unit, trend direction, and meaning."""
        return list_metrics_command.execute(ListMetricsInput())

    @server.tool()
    def get_metric_history(
        category_id: int, site_id: int, metric_key: str, start_date: date, end_date: date
    ) -> GetMetricHistoryOutput:
        """Fetch the daily history of one metric for one category/site over a date range."""
        return get_metric_history_command.execute(
            GetMetricHistoryInput(
                category_id=category_id,
                site_id=site_id,
                metric_key=metric_key,
                start_date=start_date,
                end_date=end_date,
            )
        )

    @server.tool()
    def compare_metric_periods(
        category_id: int,
        site_id: int,
        metric_key: str,
        period_a_start: date,
        period_a_end: date,
        period_b_start: date,
        period_b_end: date,
    ) -> CompareMetricPeriodsOutput:
        """Compare one metric's average value between an earlier period (a) and a later one (b)."""
        return compare_metric_periods_command.execute(
            CompareMetricPeriodsInput(
                category_id=category_id,
                site_id=site_id,
                metric_key=metric_key,
                period_a_start=period_a_start,
                period_a_end=period_a_end,
                period_b_start=period_b_start,
                period_b_end=period_b_end,
            )
        )

    @server.tool()
    def get_category_snapshot(
        category_id: int, site_id: int, as_of_date: date | None = None
    ) -> GetCategorySnapshotOutput:
        """Fetch every metric for one category/site on one day (default: the latest available)."""
        return get_category_snapshot_command.execute(
            GetCategorySnapshotInput(
                category_id=category_id, site_id=site_id, as_of_date=as_of_date
            )
        )

    @server.tool()
    def search_category_notes(
        category_id: int, query: str, top_k: int = 3
    ) -> SearchCategoryNotesOutput:
        """Retrieve analyst notes for one category that are similar to `query` (retrieval only)."""
        return search_category_notes_command.execute(
            SearchCategoryNotesInput(category_id=category_id, query=query, top_k=top_k)
        )

    return server


def main() -> None:
    server = build_server()
    server.run()


if __name__ == "__main__":
    main()
