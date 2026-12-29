"""Route a question from intent extraction to a grounded answer or clarification."""

from datetime import date
from typing import Literal

from langgraph.graph import END, StateGraph
from langgraph.graph.state import CompiledStateGraph

from category_insights.agent.category_resolution import CategoryResolutionHandler
from category_insights.agent.category_step import CategoryStep
from category_insights.agent.change_step import ChangeStep
from category_insights.agent.confirmation import PendingCategory
from category_insights.agent.conversation_steps import AnswerSteps, QuestionSteps
from category_insights.agent.follow_up import Subject, mode_request, switch_analysis
from category_insights.agent.guidance import capabilities, is_help
from category_insights.agent.intent_extraction import ConversationTurn
from category_insights.agent.metric_step import MetricStep
from category_insights.agent.query_planner import plan_query
from category_insights.agent.workflow_state import AgentState, AnswerResult
from category_insights.bootstrap import AdapterBundle
from category_insights.domain.models import QueryIntent
from category_insights.mcp_server.tools import (
    CompareMetricPeriodsCommand,
    GetCategorySnapshotCommand,
    GetMetricHistoryCommand,
    SearchCategoryNotesCommand,
)
from category_insights.settings import Settings

HISTORY_MESSAGE_LIMIT = 6


def answer_question(
    question: str,
    adapters: AdapterBundle,
    category_handlers: list[CategoryResolutionHandler],
    settings: Settings | None = None,
    now: date | None = None,
    history: list[ConversationTurn] | None = None,
) -> AnswerResult:
    """Run one turn. Passing prior messages lets a short reply answer a clarification."""
    graph = build_graph(adapters, category_handlers, settings or Settings())
    return run_turn(graph, question, now=now, history=history)


def run_turn(
    graph: CompiledStateGraph,
    question: str,
    *,
    now: date | None = None,
    history: list[ConversationTurn] | None = None,
    pending: PendingCategory | None = None,
    prepared: QueryIntent | None = None,
    subject: Subject | None = None,
    guided: bool = False,
) -> AnswerResult:
    """Reuse the compiled workflow. Each invocation receives fresh conversation state."""
    if is_help(question):
        return AnswerResult(text=capabilities(), pending=pending, showing_help=True)
    today = now or date.today()
    if subject and not pending and not prepared and (request := mode_request(question, today)):
        prepared = switch_analysis(subject, *request)
    state = graph.invoke(
        {
            "raw_question": question,
            "now": today,
            "history": history or [],
            "pending": pending,
            "prepared": prepared,
            "guided": guided,
        }
    )
    return AnswerResult(
        text=state["answer"],
        resolved=state.get("intent"),
        showing_help=state.get("showing_help", False),
        plan=state.get("plan"),
        subject=state.get("subject"),
        pending=state.get("next_pending"),
        metric_series=state.get("metric_series", {}),
        comparisons=state.get("comparisons", []),
        snapshot=state.get("snapshot"),
        clarification_required=bool(state.get("clarification")),
    )


def build_graph(
    adapters: AdapterBundle, category_handlers: list[CategoryResolutionHandler], settings: Settings
) -> CompiledStateGraph:
    graph = StateGraph(AgentState)
    _register_steps(graph, adapters, category_handlers, settings)

    graph.set_entry_point("extract_intent")
    graph.add_conditional_edges("extract_intent", _after_intent)
    graph.add_edge("resolve_site", "resolve_category")
    graph.add_conditional_edges("resolve_category", _after_category)
    graph.add_conditional_edges("plan_query", _after_plan)
    graph.add_conditional_edges("detect_change", _after_change_detection)
    graph.add_conditional_edges("fetch_data", _after_fetch)
    graph.add_edge("retrieve_notes", "format_answer")
    graph.add_edge("format_answer", END)
    graph.add_edge("clarify", END)
    return graph.compile()


def _after_intent(state: AgentState) -> Literal["clarify", "resolve_site", "__end__"]:
    if state.get("showing_help"):
        return END
    return "clarify" if state.get("clarification") else "resolve_site"


def _after_category(state: AgentState) -> Literal["clarify", "plan_query"]:
    return "clarify" if state.get("clarification") else "plan_query"


def _after_plan(state: AgentState) -> Literal["clarify", "detect_change"]:
    return "clarify" if state.get("clarification") else "detect_change"


def _after_change_detection(state: AgentState) -> Literal["clarify", "fetch_data"]:
    return "clarify" if state.get("clarification") else "fetch_data"


def _after_fetch(state: AgentState) -> Literal["retrieve_notes", "format_answer"]:
    if state["intent"].wants_explanation or state.get("unexpected_delta"):
        return "retrieve_notes"
    return "format_answer"


def _register_steps(
    graph: StateGraph,
    adapters: AdapterBundle,
    handlers: list[CategoryResolutionHandler],
    settings: Settings,
) -> None:
    questions = QuestionSteps(
        adapters.chat_model, adapters.learned_site_aliases, adapters.repository
    )
    answers = AnswerSteps(SearchCategoryNotesCommand(adapters.note_retriever))
    categories = CategoryStep(adapters.repository, handlers)
    history = GetMetricHistoryCommand(adapters.repository)
    changes = ChangeStep(history)
    metrics = MetricStep(
        history=history,
        compare=CompareMetricPeriodsCommand(adapters.repository),
        snapshot=GetCategorySnapshotCommand(adapters.repository),
        delta_threshold=settings.category_insights_unexpected_delta_threshold,
    )
    graph.add_node("extract_intent", questions.extract_intent)
    graph.add_node("resolve_site", questions.resolve_site)
    graph.add_node("resolve_category", categories.resolve)
    graph.add_node("plan_query", plan_query)
    graph.add_node("detect_change", changes.detect)
    graph.add_node("fetch_data", metrics.fetch)
    graph.add_node("retrieve_notes", answers.retrieve_notes)
    graph.add_node("format_answer", answers.format_answer)
    graph.add_node("clarify", answers.clarify)
