"""Choose one query shape and keep its evidence alongside the display text."""

from dataclasses import dataclass

from category_insights.agent.answer_formatting import (
    format_metric_series,
    format_period_comparison,
    format_snapshot,
)
from category_insights.agent.workflow_state import AgentState, requested_metrics
from category_insights.domain.models import DateRange
from category_insights.domain.ports import MetricDataUnavailableError
from category_insights.mcp_server.tools import (
    CompareMetricPeriodsCommand,
    CompareMetricPeriodsInput,
    GetCategorySnapshotCommand,
    GetCategorySnapshotInput,
    GetMetricHistoryCommand,
    GetMetricHistoryInput,
)


@dataclass(frozen=True)
class MetricStep:
    history: GetMetricHistoryCommand
    compare: CompareMetricPeriodsCommand
    snapshot: GetCategorySnapshotCommand
    delta_threshold: float

    def fetch(self, state: AgentState) -> AgentState:
        intent = state["intent"]
        if intent.date_range and intent.comparison_range:
            return self._compare_periods(state, intent.comparison_range, intent.date_range)
        period = intent.date_range or intent.comparison_range
        if period:
            return self._read_history(state, period)
        return self._latest_snapshot(state)

    def _compare_periods(
        self, state: AgentState, baseline: DateRange, current: DateRange
    ) -> AgentState:
        lines = []
        comparisons = []
        for key in requested_metrics(state["intent"]):
            request = CompareMetricPeriodsInput(
                category_id=state["category_match"].category_id,
                site_id=state["site_id"],
                metric_key=key,
                period_a_start=baseline.start,
                period_a_end=baseline.end,
                period_b_start=current.start,
                period_b_end=current.end,
            )
            try:
                comparison = self.compare.execute(request).comparison
            except MetricDataUnavailableError as error:
                # Keep the successful metrics in the same order as the request.
                lines.append(str(error))
                continue
            comparisons.append(comparison)
            lines.append(format_period_comparison(comparison))

        return {
            "data_lines": lines,
            "comparisons": comparisons,
            "unexpected_delta": any(
                abs(item.pct_delta) * 100 >= self.delta_threshold for item in comparisons
            ),
        }

    def _read_history(self, state: AgentState, period: DateRange) -> AgentState:
        series = {}
        lines = []
        for key in requested_metrics(state["intent"]):
            request = GetMetricHistoryInput(
                category_id=state["category_match"].category_id,
                site_id=state["site_id"],
                metric_key=key,
                start_date=period.start,
                end_date=period.end,
            )
            points = self.history.execute(request).points
            series[key] = points
            lines.append(format_metric_series(key, points))
        return {"data_lines": lines, "metric_series": series}

    def _latest_snapshot(self, state: AgentState) -> AgentState:
        request = GetCategorySnapshotInput(
            category_id=state["category_match"].category_id, site_id=state["site_id"]
        )
        snapshot = self.snapshot.execute(request).snapshot
        if snapshot and state["intent"].metric_keys:
            selected = {
                k: v for k, v in snapshot.metrics.items() if k in state["intent"].metric_keys
            }
            snapshot = snapshot.model_copy(update={"metrics": selected}) if selected else None
        return {"data_lines": [format_snapshot(snapshot)], "snapshot": snapshot}
