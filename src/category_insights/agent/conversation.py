"""Single-turn orchestration for a caller-owned conversation."""

from dataclasses import dataclass, replace
from datetime import date

from langgraph.graph.state import CompiledStateGraph

from category_insights.agent import intent_extraction
from category_insights.agent.dialogue import (
    COMMANDS,
    NO,
    YES,
    Session,
    Stage,
    category_name,
    choose,
    follow_up,
    normalize,
)
from category_insights.agent.follow_up import mode_request
from category_insights.agent.graph import HISTORY_MESSAGE_LIMIT, run_turn
from category_insights.agent.guidance import capabilities, is_help
from category_insights.agent.workflow_state import AnswerResult
from category_insights.domain.models import Category, QueryIntent
from category_insights.domain.ports import ChatModel

Turn = tuple[Session, AnswerResult]


def ask(session: Session, message: str) -> Turn:
    return session, AnswerResult(text=message, clarification_required=True)


def new_category() -> Turn:
    return ask(Session(Stage.CATEGORY), "Which category would you like to explore?")


@dataclass(frozen=True)
class ConversationManager:
    graph: CompiledStateGraph
    model: ChatModel
    categories: list[Category]
    today: date

    def turn(self, session: Session, message: str, prepared: QueryIntent | None = None) -> Turn:
        if prepared:
            return self._execute(session, prepared)
        if is_help(message):
            return session, AnswerResult(text=capabilities(), showing_help=True)
        text = normalize(message)
        if command := COMMANDS.get(text):
            return self._command(session, command)
        if text in YES | NO:
            return self._decision(session, text in YES)
        value = text.removeprefix("what about ").removeprefix("how about ").removeprefix("מה לגבי ")
        if name := category_name(value, self.categories):
            return self._category(session, name)
        context = session.draft or session.active
        if context and (query := follow_up(context, value, self.today)):
            if (
                session.stage == Stage.OPTIONS
                and context.analysis == "compare"
                and context.date_range
                and not context.comparison_range
                and query.analysis == "compare"
                and query.date_range
                and query.date_range != context.date_range
            ):
                query = context.model_copy(update={"comparison_range": query.date_range})
            return self._execute(session, query)
        if not context and (request := mode_request(value, self.today)):
            mode, period = request
            query = QueryIntent(
                category_mention=None,
                analysis=mode,
                raw_question=message,
                date_range=period,
                wants_explanation=mode == "investigate",
            )
            return ask(
                Session(Stage.CATEGORY, draft=query), "Which category would you like to explore?"
            )
        return self._interpret(session, message)

    def _command(self, session: Session, command: str) -> Turn:
        if command in {"reset", "finish"}:
            return Session(), AnswerResult(
                text="Analysis ended. Enter a category to start again."
                if command == "finish"
                else "Starting fresh. Which category would you like to explore?"
            )
        if command == "new_category":
            return new_category()
        if command == "cancel":
            return session.cancel(), AnswerResult(text="Cancelled. No new analysis was run.")
        if command == "back":
            if session.stage not in {Stage.IDLE, Stage.RESULTS}:
                return self._command(session, "cancel")
            if session.previous:
                return self._execute(session, session.previous)
            return session, AnswerResult(text="There is no previous analysis to restore.")
        if not session.active:
            return new_category()
        if command == "edit":
            return self._execute(
                session,
                session.active.model_copy(
                    update={
                        "analysis": "choose",
                        "date_range": None,
                        "comparison_range": None,
                        "wants_explanation": False,
                    }
                ),
            )
        return ask(
            replace(session.cancel(), stage=Stage.SAME),
            f"Continue with {session.active.category_mention} or choose a different category?",
        )

    def _decision(self, session: Session, yes: bool) -> Turn:
        if session.pending:
            return self._run(session, "confirm" if yes else "no")
        if session.stage == Stage.SAME:
            return self._command(session, "edit") if yes else new_category()
        if session.stage == Stage.KEEP and session.target and session.active:
            query = choose(session.target)
            if yes:
                query = session.active.model_copy(
                    update={
                        "category_mention": session.target,
                        "raw_question": f"{session.active.analysis} for {session.target}",
                    }
                )
            return self._execute(session.cancel(), query)
        return ask(session, "There is no choice to confirm. Enter a category or a question.")

    def _category(self, session: Session, name: str) -> Turn:
        if session.pending:
            return self._run(session, name)
        if session.stage == Stage.CATEGORY and session.draft:
            return self._execute(
                session, session.draft.model_copy(update={"category_mention": name})
            )
        if session.active and name != session.active.category_mention:
            return ask(
                replace(session.cancel(), stage=Stage.KEEP, target=name),
                f"Switch to {name}. Keep the same analysis settings or start fresh?",
            )
        return self._execute(session, choose(name))

    def _interpret(self, session: Session, message: str) -> Turn:
        # The transcript shown on screen never supplies implicit filters.
        history = list(session.history)
        if context := session.draft or session.active:
            history.insert(
                0,
                (
                    "assistant",
                    "Current selection " + context.model_dump_json(exclude={"raw_question"}),
                ),
            )
        fields = intent_extraction.read_fields(message, self.model, self.today, history)
        if fields.action not in ("query", "follow_up"):
            if (
                fields.action == "new_category"
                and fields.category_mention
                and (name := category_name(normalize(fields.category_mention), self.categories))
            ):
                return self._category(session, name)
            return self._command(session, fields.action)
        if fields.analysis == "help":
            return session, AnswerResult(text=capabilities(), showing_help=True)
        query = intent_extraction.resolve_intent(fields, message, self.model, self.today)
        if (
            query.category_mention
            and query.analysis == "choose"
            and (name := category_name(normalize(query.category_mention), self.categories))
        ):
            return self._category(session, name)
        if fields.action == "follow_up" and context:
            query = merge_follow_up(context, query)
        return self._execute(session, query)

    def _execute(self, session: Session, query: QueryIntent) -> Turn:
        # Fresh prepared input supersedes stale pending choices.
        return self._run(session.cancel(), query.raw_question, query)

    def _run(self, session: Session, message: str, query: QueryIntent | None = None) -> Turn:
        result = run_turn(
            self.graph,
            message,
            now=self.today,
            history=list(session.history),
            pending=session.pending,
            prepared=query,
            guided=True,
        )
        resolved = result.resolved
        if not resolved:
            return session, result
        if subject := result.subject:
            resolved = resolved.model_copy(
                update={
                    "category_mention": subject.category,
                    "site_mention": subject.market,
                    "analysis": resolved.analysis or infer_mode(resolved),
                }
            )
        if not result.clarification_required:
            return session.complete(resolved), result
        transcript = (*session.history, ("user", message), ("assistant", result.text))
        stage = Stage.OPTIONS if result.plan else Stage.CATEGORY
        if result.pending and result.pending.suggestion:
            stage = Stage.CONFIRM
        return replace(
            session,
            stage=stage,
            draft=result.plan or resolved,
            pending=result.pending,
            history=transcript[-HISTORY_MESSAGE_LIMIT:],
        ), result


def infer_mode(query: QueryIntent) -> str:
    if query.wants_explanation:
        return "investigate"
    if query.comparison_range:
        return "compare"
    return "trends" if query.date_range else "overview"


def merge_follow_up(context: QueryIntent, query: QueryIntent) -> QueryIntent:
    if query.category_mention and normalize(query.category_mention) != normalize(
        context.category_mention or ""
    ):
        return query
    updates = {
        "category_mention": context.category_mention,
        "site_mention": query.site_mention or context.site_mention,
        "metric_keys": query.metric_keys or context.metric_keys,
    }
    if query.analysis is None or query.analysis == context.analysis:
        updates["analysis"] = query.analysis or context.analysis
        if not query.date_range and not query.comparison_range:
            updates.update(date_range=context.date_range, comparison_range=context.comparison_range)
    if updates.get("analysis") == "investigate":
        updates["wants_explanation"] = True
    return query.model_copy(update=updates)
