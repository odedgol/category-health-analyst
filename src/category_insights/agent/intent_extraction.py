"""Extract untrusted fields, then resolve dates and keep only registered metrics."""

from datetime import date

from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from category_insights.agent.date_ranges import resolve_date_range
from category_insights.agent.follow_up import mode_request
from category_insights.agent.intent_prompt import ConversationTurn as ConversationTurn
from category_insights.agent.intent_prompt import build_extraction_prompt
from category_insights.domain.models import Analysis, DateRange, QueryIntent
from category_insights.domain.ports import ChatModel
from category_insights.metrics import METRICS_BY_KEY


class ExtractedFields(BaseModel):
    """The LLM's raw read of the question, before date phrases are resolved."""

    analysis: Analysis | None = None
    category_mention: str | None
    site_mention: str | None = None
    metric_keys: list[str] = Field(default_factory=list)
    date_phrase: str | None = None
    comparison_phrase: str | None = None
    wants_explanation: bool = False


def extract_intent(
    question: str,
    chat_model: ChatModel,
    now: date,
    history: list[ConversationTurn] | None = None,
) -> QueryIntent:
    prompt = build_extraction_prompt(question, now, history or [])
    model = chat_model.with_structured_output(ExtractedFields)
    fields = model.invoke([HumanMessage(content=prompt)])
    # History-only callers may recover the subject from the model. Discard
    # obsolete date phrases before attempting date parsing or model fallbacks.
    if request := mode_request(question, now):
        mode, period = request
        return QueryIntent(
            analysis=mode,
            category_mention=fields.category_mention,
            site_mention=fields.site_mention,
            metric_keys=[key for key in fields.metric_keys if key in METRICS_BY_KEY],
            date_range=period,
            wants_explanation=mode == "investigate",
            raw_question=question,
        )
    if fields.analysis == "help":
        return QueryIntent(analysis="help", category_mention=None, raw_question=question)
    return _resolve_fields(fields, question, chat_model, now)


def _resolve_fields(
    fields: ExtractedFields, question: str, model: ChatModel, now: date
) -> QueryIntent:
    def resolve(phrase: str | None) -> DateRange | None:
        return resolve_date_range(phrase, model, now) if phrase else None

    return QueryIntent(
        analysis=fields.analysis,
        category_mention=fields.category_mention,
        site_mention=fields.site_mention,
        metric_keys=[key for key in fields.metric_keys if key in METRICS_BY_KEY],
        date_range=resolve(fields.date_phrase),
        comparison_range=resolve(fields.comparison_phrase),
        wants_explanation=fields.wants_explanation or fields.analysis == "investigate",
        raw_question=question,
    )
