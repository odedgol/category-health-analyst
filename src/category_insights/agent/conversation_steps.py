"""Interpret the conversation and present evidence to the user."""

from dataclasses import dataclass

from category_insights.agent import answer_formatting, intent_extraction
from category_insights.agent.site_resolution import LearnedSiteAliases, resolve_site_with_learning
from category_insights.agent.workflow_state import AgentState
from category_insights.domain.ports import ChatModel
from category_insights.mcp_server.tools import SearchCategoryNotesCommand, SearchCategoryNotesInput


@dataclass(frozen=True)
class QuestionSteps:
    model: ChatModel
    aliases: LearnedSiteAliases

    def extract_intent(self, state: AgentState) -> AgentState:
        intent = intent_extraction.extract_intent(
            state["raw_question"], self.model, state["now"], history=state.get("history")
        )
        return {"intent": intent}

    def resolve_site(self, state: AgentState) -> AgentState:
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
        return {"answer": answer_formatting.format_answer(state["data_lines"], notes)}

    def clarify(self, state: AgentState) -> AgentState:
        return {"answer": state["clarification"]}
