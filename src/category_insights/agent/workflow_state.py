"""Shared graph state and the result returned to UI and MCP clients."""

from dataclasses import dataclass, field
from datetime import date
from typing import TypedDict

from category_insights.agent.confirmation import PendingCategory
from category_insights.agent.follow_up import Subject
from category_insights.agent.intent_extraction import ConversationTurn
from category_insights.domain.models import (
    CategoryMatch,
    CategorySnapshot,
    MetricPoint,
    NoteChunk,
    PeriodComparison,
    QueryIntent,
)
from category_insights.metrics import METRICS


def requested_metrics(intent: QueryIntent) -> list[str]:
    return intent.metric_keys or [metric.key for metric in METRICS]


@dataclass(frozen=True)
class AnswerResult:
    """Clients can chart the original data without parsing the answer text."""

    text: str
    resolved: QueryIntent | None = None
    subject: Subject | None = None
    showing_help: bool = False
    plan: QueryIntent | None = None
    metric_series: dict[str, list[MetricPoint]] = field(default_factory=dict)
    comparisons: list[PeriodComparison] = field(default_factory=list)
    snapshot: CategorySnapshot | None = None
    clarification_required: bool = False
    pending: PendingCategory | None = None


class AgentState(TypedDict, total=False):
    """Each step returns only the fields it contributes."""

    pending: PendingCategory | None
    next_pending: PendingCategory
    resumed: bool
    showing_help: bool
    subject: Subject
    guided: bool
    prepared: QueryIntent | None
    plan: QueryIntent
    raw_question: str
    now: date
    history: list[ConversationTurn]
    intent: QueryIntent
    site_id: int
    category_match: CategoryMatch
    clarification: str
    investigation_summary: str
    data_lines: list[str]
    metric_series: dict[str, list[MetricPoint]]
    comparisons: list[PeriodComparison]
    snapshot: CategorySnapshot | None
    unexpected_delta: bool
    notes: list[NoteChunk]
    answer: str
