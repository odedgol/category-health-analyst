"""Conversation policy. Each caller owns one immutable session."""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from category_insights.agent.confirmation import PendingCategory
from category_insights.agent.follow_up import Subject, _period, mode_request, switch_analysis
from category_insights.agent.intent_extraction import ConversationTurn
from category_insights.domain.models import Category, QueryIntent
from category_insights.metrics import METRICS
from category_insights.sites import SITES_BY_ID, match_known_site


class Stage(StrEnum):
    IDLE = "idle"
    CATEGORY = "category"
    CONFIRM = "confirm"
    SAME = "same_category"
    KEEP = "keep_settings"
    OPTIONS = "options"
    RESULTS = "results"


@dataclass(frozen=True)
class Session:
    stage: Stage = Stage.IDLE
    active: QueryIntent | None = None
    previous: QueryIntent | None = None
    draft: QueryIntent | None = None
    pending: PendingCategory | None = None
    target: str | None = None
    history: tuple[ConversationTurn, ...] = ()

    def cancel(self) -> "Session":
        return Session(Stage.RESULTS, self.active, self.previous) if self.active else Session()

    def complete(self, query: QueryIntent) -> "Session":
        return Session(Stage.RESULTS, query, self.active)


_COMMANDS = {
    "reset": (
        "reset",
        "start over",
        "start again",
        "restart",
        "new chat",
        "from scratch",
        "התחל מחדש",
        "נתחיל מחדש",
        "בוא נתחיל מההתחלה",
        "מההתחלה",
        "איפוס",
    ),
    "finish": ("done", "i'm done", "i am done", "finished", "סיימתי", "סיימנו"),
    "new_category": (
        "new category",
        "different category",
        "start a new category",
        "קטגוריה חדשה",
        "קטגוריה אחרת",
        "בוא נתחיל קטגוריה חדשה",
    ),
    "ambiguous": (
        "something else",
        "let's investigate something else",
        "משהו אחר",
        "בוא נחקור משהו אחר",
    ),
    "cancel": ("cancel", "never mind", "ביטול", "בטל"),
    "back": ("go back", "undo", "back", "חזור", "חזרה"),
    "edit": ("edit filters", "עריכת מסננים"),
}
COMMANDS = {phrase: action for action, phrases in _COMMANDS.items() for phrase in phrases}
YES = {"yes", "confirm", "כן", "same category", "keep settings", "ok", "מאשר"}
NO = {"no", "לא", "start fresh", "nope"}


def normalize(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").strip(" .!?").split())


def category_name(text: str, categories: list[Category]) -> str | None:
    exact = [c.name for c in categories if normalize(c.name) == text]
    choices = exact or [c.name for c in categories if text in map(normalize, c.aliases)]
    return choices[0] if len(choices) == 1 else None


def choose(name: str) -> QueryIntent:
    return QueryIntent(analysis="choose", category_mention=name, raw_question=name)


def change_market(query: QueryIntent, market: str) -> QueryIntent:
    return query.model_copy(
        update={
            "site_mention": market,
            "raw_question": f"{query.analysis} for {query.category_mention} in {market}",
        }
    )


def follow_up(query: QueryIntent, text: str, today: date) -> QueryIntent | None:
    if request := mode_request(text, today):
        subject = Subject(query.category_mention, query.site_mention, tuple(query.metric_keys))
        return switch_analysis(subject, *request)
    market = match_known_site(text)
    if market is not None:
        return change_market(query, SITES_BY_ID[market].name)
    if text in {"why", "why did it happen", "why did that happen", "למה", "למה זה קרה"}:
        return query.model_copy(
            update={
                "raw_question": f"Explain changes for {query.category_mention}",
                "wants_explanation": True,
                "analysis": "investigate",
            }
        )
    phrase = text.removesuffix(" instead")
    phrase = {
        "שבוע שעבר": "last week",
        "בשבוע שעבר": "last week",
        "בשבוע האחרון": "last 7 days",
        "שבוע אחרון": "last 7 days",
        "חודש שעבר": "last month",
        "בחודש האחרון": "last 30 days",
    }.get(phrase, phrase)
    if period := _period(phrase, today):
        mode = query.analysis if query.analysis in ("compare", "investigate") else "trends"
        return query.model_copy(
            update={
                "date_range": period,
                "comparison_range": None,
                "analysis": mode,
                "raw_question": f"{mode} for {query.category_mention} {phrase}",
            }
        )
    for metric in METRICS:
        if text.removeprefix("only ") in {metric.key, metric.display_name.casefold()}:
            return query.model_copy(update={"metric_keys": [metric.key], "raw_question": text})
    return None
