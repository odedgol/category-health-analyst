"""Infer comparison periods only for undated explanation requests."""

from dataclasses import dataclass
from datetime import date, timedelta

from category_insights.agent.change_detection import find_change_points
from category_insights.agent.workflow_state import AgentState, requested_metrics
from category_insights.domain.models import DateRange, QueryIntent
from category_insights.mcp_server.tools import GetMetricHistoryCommand, GetMetricHistoryInput
from category_insights.metrics import get_metric

_LOOKBACK = timedelta(days=150)
_WEEK = timedelta(days=7)
_DAY = timedelta(days=1)


@dataclass(frozen=True)
class ChangeStep:
    history: GetMetricHistoryCommand

    def detect(self, state: AgentState) -> AgentState:
        intent = state["intent"]
        if not intent.wants_explanation or intent.date_range or intent.comparison_range:
            return {}

        candidates = self._find_changes(state)
        dates = {day for days in candidates.values() for day in days}
        if not dates:
            if intent.analysis == "investigate":
                return {
                    "investigation_summary": "No clear change point found in the available "
                    "data for the last 150 days. Showing the latest snapshot."
                }
            return {}
        if len(dates) > 1:
            return {"clarification": _ask_which_change(candidates)}
        return {"intent": _compare_weeks(intent, sorted(candidates), next(iter(dates)))}

    def _find_changes(self, state: AgentState) -> dict[str, list[date]]:
        changes = {}
        for key in requested_metrics(state["intent"]):
            request = GetMetricHistoryInput(
                category_id=state["category_match"].category_id,
                site_id=state["site_id"],
                metric_key=key,
                start_date=state["now"] - _LOOKBACK,
                end_date=state["now"],
            )
            points = self.history.execute(request).points
            if dates := find_change_points(points):
                changes[key] = dates
        return changes


def _compare_weeks(intent: QueryIntent, keys: list[str], day: date) -> QueryIntent:
    before = DateRange(start=day - _WEEK, end=day - _DAY, label=f"the week before {day}")
    after = DateRange(start=day, end=day + _WEEK - _DAY, label=f"the week of {day}")
    return intent.model_copy(
        update={
            "metric_keys": keys,
            "comparison_range": before,
            "date_range": after,
        }
    )


def _ask_which_change(changes: dict[str, list[date]]) -> str:
    hints = [
        f"{get_metric(key).display_name} around {', '.join(map(str, days))}"
        for key, days in changes.items()
    ]
    return (
        "I see a notable change in "
        + "; ".join(hints)
        + ". Which date or period are you asking about?"
    )
