"""Decide whether a category match is safe to use or needs confirmation."""

from dataclasses import dataclass

from category_insights.agent.category_resolution import CategoryResolutionHandler, resolve_category
from category_insights.agent.confirmation import PendingCategory, prompt
from category_insights.agent.follow_up import Subject
from category_insights.agent.intent_extraction import ConversationTurn
from category_insights.agent.workflow_state import AgentState
from category_insights.domain.models import Category, CategoryMatch
from category_insights.domain.ports import MetricsRepository
from category_insights.sites import SITES_BY_ID

_MISSING = "Which category are you asking about?"
_UNKNOWN = "I don't recognize a category called "
_AMBIGUOUS = "Did you mean "


@dataclass(frozen=True)
class CategoryStep:
    repository: MetricsRepository
    handlers: list[CategoryResolutionHandler]

    def resolve(self, state: AgentState) -> AgentState:
        categories = self.repository.list_categories()
        mention = state["intent"].category_mention
        if state.get("resumed") and not mention:
            return {
                "clarification": _MISSING + _example_categories_hint(categories),
                "next_pending": PendingCategory(state["intent"], state["site_id"], None),
            }
        if mention is None:
            return {"clarification": _MISSING + _example_categories_hint(categories)}

        match = self._match(mention, categories, state)
        if match is None or match.confidence == "low":
            return {
                "clarification": (
                    f"{_UNKNOWN}{mention!r}. Could you rephrase, or use the category's exact name?"
                    + _example_categories_hint(categories)
                )
            }
        if match.confidence == "medium":
            return {
                "category_match": match,
                "clarification": prompt(match.name),
                "next_pending": PendingCategory(state["intent"], state["site_id"], match),
            }
        subject = Subject(
            match.name, SITES_BY_ID[state["site_id"]].name, tuple(state["intent"].metric_keys)
        )
        return {"category_match": match, "subject": subject}

    def _match(
        self, mention: str, categories: list[Category], state: AgentState
    ) -> CategoryMatch | None:
        match = resolve_category(mention, categories, self.handlers)
        if match and match.confidence != "low":
            return match
        # Extraction can retain the old name after the user corrects it.
        if _asked_for_category(state.get("history")):
            return resolve_category(state["raw_question"], categories, self.handlers)
        return match


def _asked_for_category(history: list[ConversationTurn] | None) -> bool:
    if not history:
        return False
    role, text = history[-1]
    return role == "assistant" and text.startswith((_MISSING, _UNKNOWN, _AMBIGUOUS))


def _example_categories_hint(categories: list[Category]) -> str:
    examples = ", ".join(category.name for category in categories[:3])
    return f" For example: {examples}." if examples else ""
