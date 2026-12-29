"""Ask only for missing information before fetching category metrics."""

from category_insights.agent.workflow_state import AgentState
from category_insights.sites import SITES_BY_ID


def plan_query(state: AgentState) -> AgentState:
    intent = state["intent"]
    has_period = intent.date_range or intent.comparison_range
    name = state["category_match"].name
    if intent.analysis == "compare" and not (intent.date_range and intent.comparison_range):
        question = (
            "Which period should I compare it with?"
            if has_period
            else "Which two periods should I compare?"
        )
    elif state.get("guided") and intent.analysis == "investigate" and not has_period:
        question = "Which period should I investigate?"
    elif intent.analysis == "trends" and not has_period:
        question = "Which period should I chart?"
    elif (
        not has_period
        and not intent.wants_explanation
        and (
            intent.analysis == "choose"
            or (
                intent.analysis is None
                and not intent.metric_keys
                and intent.raw_question.strip(" .?!").casefold()
                in {name.casefold(), (intent.category_mention or "").casefold()}
                and not state.get("resumed")
                and not state.get("history")
            )
        )
    ):
        question = "Would you like an overview, a trend, a comparison or an investigation?"
    else:
        return {}
    market = SITES_BY_ID[state["site_id"]].name
    return {
        "clarification": f"{name} · {market} — {question}",
        "plan": intent.model_copy(update={"category_mention": name, "site_mention": market}),
    }
