"""Interpret the conversation and present evidence to the user."""

from dataclasses import dataclass

from category_insights.agent import answer_formatting, intent_extraction
from category_insights.agent.confirmation import resolve_reply
from category_insights.agent.guidance import capabilities
from category_insights.agent.site_resolution import LearnedSiteAliases, resolve_site_with_learning
from category_insights.agent.workflow_state import AgentState
from category_insights.domain.ports import ChatModel, MetricsRepository
from category_insights.mcp_server.tools import SearchCategoryNotesCommand, SearchCategoryNotesInput


@dataclass(frozen=True)
class QuestionSteps:
    model: ChatModel
    aliases: LearnedSiteAliases
    repository: MetricsRepository

    def extract_intent(self, state: AgentState) -> AgentState:
        if prepared := state.get("prepared"):
            return {"intent": prepared, "raw_question": prepared.raw_question}
        history = state.get("history", [])
        pending = state.get("pending")
        if (
            history
            and history[-1][0] == "assistant"
            and (pending or history[-1][1].startswith("Did you mean "))
        ):
            choice = resolve_reply(
                state["raw_question"], history[-1][1], self.repository.list_categories(), pending
            )
            if choice is not None:
                return self._resume(state, choice)
        intent = intent_extraction.extract_intent(
            state["raw_question"], self.model, state["now"], history=state.get("history")
        )
        if intent.analysis == "help":
            return {"answer": capabilities(), "showing_help": True}
        return {"intent": intent}

    def _resume(self, state: AgentState, choice: str) -> AgentState:
        pending = state.get("pending")
        if pending:
            intent = pending.intent
        else:
            # Stateless callers send transcript only. Recover the original request.
            previous = state["history"][:-1]
            if not previous or previous[-1][0] != "user":
                return {"clarification": "Please repeat the full category question."}
            intent = intent_extraction.extract_intent(
                previous[-1][1], self.model, state["now"], history=previous[:-1]
            )
        return {
            "intent": intent.model_copy(update={"category_mention": choice or None}),
            "raw_question": intent.raw_question,
            "resumed": True,
        }

    def resolve_site(self, state: AgentState) -> AgentState:
        if state.get("resumed") and (pending := state.get("pending")):
            return {"site_id": pending.site_id}
        site_id = resolve_site_with_learning(state["intent"].site_mention, self.model, self.aliases)
        return {"site_id": site_id}


@dataclass(frozen=True)
class AnswerSteps:
    notes: SearchCategoryNotesCommand

    def retrieve_notes(self, state: AgentState) -> AgentState:
        request = SearchCategoryNotesInput(
            category_id=state["category_match"].category_id, query=state["raw_question"]
        )
        return {"notes": self.notes.execute(request).notes}

    def format_answer(self, state: AgentState) -> AgentState:
        notes = answer_formatting.format_notes(state.get("notes", []))
        answer = answer_formatting.format_answer(state["data_lines"], notes)
        if state["intent"].analysis == "investigate":
            if summary := state.get("investigation_summary"):
                answer = f"{summary}\n\n{answer}"
            scope = state["subject"]
            answer = f"**Investigation · {scope.category} · {scope.market}**\n\n{answer}"
            if not notes:
                answer += "\n\nNo matching analyst notes were found. The cause is unverified."
        elif state.get("resumed"):
            answer = f"{state['category_match'].name} — {answer}"
        return {"answer": answer}

    def clarify(self, state: AgentState) -> AgentState:
        return {"answer": state["clarification"]}
