"""Exercise query selection and routing without compiling a graph or calling a model."""

from datetime import date
from unittest.mock import Mock

import pytest

from category_insights.agent.change_step import ChangeStep
from category_insights.agent.metric_step import MetricStep
from category_insights.agent.workflow_state import AgentState
from category_insights.domain.models import CategoryMatch, DateRange, PeriodComparison, QueryIntent
from category_insights.domain.ports import MetricDataUnavailableError, MetricsRepository
from category_insights.mcp_server.tools import (
    CompareMetricPeriodsCommand,
    GetCategorySnapshotCommand,
    GetMetricHistoryCommand,
)

BEFORE = DateRange(start=date(2026, 1, 1), end=date(2026, 1, 7))
AFTER = DateRange(start=date(2026, 1, 8), end=date(2026, 1, 14))


def metric_step(repository: MetricsRepository) -> MetricStep:
    return MetricStep(
        history=GetMetricHistoryCommand(repository),
        compare=CompareMetricPeriodsCommand(repository),
        snapshot=GetCategorySnapshotCommand(repository),
        delta_threshold=10,
    )


def question(intent: QueryIntent) -> AgentState:
    return AgentState(
        intent=intent,
        site_id=0,
        category_match=CategoryMatch(category_id=1, name="Cameras", confidence="high", score=1),
    )


def test_single_comparison_range_reads_history_without_inferring_another_period():
    repo = Mock(spec=MetricsRepository)
    repo.get_metric_series.return_value = []
    state = question(
        QueryIntent(
            raw_question="Why did the image count change?",
            category_mention="Cameras",
            comparison_range=BEFORE,
            metric_keys=["image_count"],
            wants_explanation=True,
        )
    )
    assert ChangeStep(GetMetricHistoryCommand(repo)).detect(state) == {}
    repo.get_metric_series.assert_not_called()
    result = metric_step(repo).fetch(state)
    assert result["metric_series"] == {"image_count": []}
    repo.get_metric_series.assert_called_once_with(
        category_id=1,
        site_id=0,
        metric_key="image_count",
        start=BEFORE.start,
        end=BEFORE.end,
    )
    repo.compare_periods.assert_not_called()


@pytest.mark.parametrize(("value", "unexpected"), [(90, True), (91, False)])
def test_missing_metric_preserves_later_results_and_inclusive_delta_threshold(value, unexpected):
    repo = Mock(spec=MetricsRepository)
    comparison = PeriodComparison(
        category_id=1,
        site_id=0,
        metric_key="image_count",
        period_a=BEFORE,
        period_b=AFTER,
        value_a=100,
        value_b=value,
        absolute_delta=value - 100,
        pct_delta=(value - 100) / 100,
        improved=False,
    )
    repo.compare_periods.side_effect = [MetricDataUnavailableError("missing baseline"), comparison]
    state = question(
        QueryIntent(
            raw_question="Compare both weeks",
            category_mention="Cameras",
            metric_keys=["not_aligned_tax_count", "image_count"],
            comparison_range=BEFORE,
            date_range=AFTER,
        )
    )
    result = metric_step(repo).fetch(state)
    assert result["data_lines"][0] == "missing baseline"
    assert "Image count" in result["data_lines"][1]
    assert result["comparisons"] == [comparison]
    assert result["unexpected_delta"] is unexpected
