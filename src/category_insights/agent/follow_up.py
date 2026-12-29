"""Keep the subject of an analysis separate from its operation and time windows."""

from dataclasses import dataclass
from datetime import date

from category_insights.agent.date_ranges import parse_known_phrase
from category_insights.domain.models import Analysis, DateRange, QueryIntent

_MODES: dict[str, Analysis] = {
    "overview": "overview",
    "snapshot": "overview",
    "סקירה": "overview",
    "trends": "trends",
    "trend": "trends",
    "מגמות": "trends",
    "מגמה": "trends",
    "compare": "compare",
    "compare periods": "compare",
    "השוואה": "compare",
    "investigate": "investigate",
    "investigate anomalies": "investigate",
    "חקירה": "investigate",
}


@dataclass(frozen=True)
class Subject:
    category: str
    market: str
    metrics: tuple[str, ...]


def _period(phrase: str, today: date) -> DateRange | None:
    try:
        return parse_known_phrase(phrase, today)
    except (ValueError, OverflowError):
        return None


def trend_reply(plan: QueryIntent | None, reply: str, today: date) -> QueryIntent | None:
    if not plan or plan.analysis != "trends":
        return None
    period = _period(reply.strip(" .!?"), today)
    if not period:
        return None
    return plan.model_copy(
        update={
            "date_range": period,
            "comparison_range": None,
            "raw_question": f"Trends for {plan.category_mention} in {plan.site_mention} {reply}",
        }
    )


def mode_request(question: str, today: date) -> tuple[Analysis, DateRange | None] | None:
    text = " ".join(question.strip(" ?!.").casefold().split())
    for prefix in ("please show me ", "show me ", "show ", "please "):
        if text.startswith(prefix):
            text = text.removeprefix(prefix)
            break
    if text in _MODES:
        return _MODES[text], None
    for label, mode in _MODES.items():
        if mode == "trends" and text.startswith(label + " "):
            phrase = text.removeprefix(label + " ").removeprefix("for ").removeprefix("the ")
            if period := _period(phrase, today):
                return mode, period
    return None


def switch_analysis(subject: Subject, mode: Analysis, period: DateRange | None) -> QueryIntent:
    return QueryIntent(
        analysis=mode,
        category_mention=subject.category,
        site_mention=subject.market,
        metric_keys=list(subject.metrics),
        date_range=period,
        wants_explanation=mode == "investigate",
        raw_question=f"{mode.title()} for {subject.category} in {subject.market}",
    )
