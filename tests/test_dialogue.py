"""Multi-turn tests use a real graph and warehouse, with no live provider calls."""

import pytest

from benchmarks.workload import TODAY, offline_runtime
from category_insights.agent.conversation import ConversationManager
from category_insights.agent.dialogue import Session, Stage
from category_insights.agent.graph import build_graph
from category_insights.agent.intent_extraction import ExtractedFields
from category_insights.domain.models import Category


@pytest.fixture
def manager(fake_chat_model):
    with offline_runtime(0) as (adapters, handlers, settings):
        adapters.repository.insert_categories(
            [Category(category_id=2, name="Shoes", aliases=["trainers"])]
        )
        yield ConversationManager(
            build_graph(adapters, handlers, settings),
            fake_chat_model,
            adapters.repository.list_categories(),
            TODAY,
        )


def play(manager, *turns):
    state = Session()
    for message in turns:
        state, answer = manager.turn(state, message)
    return state, answer


def test_investigate_market_category_and_back(manager):
    state, result = play(manager, "היי", "Investigate", "Cameras", "last week")
    assert len(result.metric_series["image_count"]) == 7
    germany, _ = manager.turn(state, "What about Germany?")
    assert germany.active.site_mention == "Germany"
    assert germany.active.date_range == state.active.date_range
    choice, _ = manager.turn(germany, "What about trainers?")
    assert choice.stage == Stage.KEEP
    switched, _ = manager.turn(choice, "כן")
    assert switched.active.category_mention == "Shoes"
    assert switched.active.site_mention == "Germany"
    restored, _ = manager.turn(switched, "Go back")
    assert restored.active == germany.active
    fresh, _ = manager.turn(choice, "Start fresh")
    assert fresh.draft.site_mention == "US" and fresh.draft.date_range is None
    assert not manager.model.structured_call_counts


def test_unclear_no_then_new_category(manager):
    state, _ = play(manager, "Cameras", "Overview", "something else")
    assert state.stage == Stage.SAME
    other, _ = manager.turn(state, "לא")
    assert other.stage == Stage.CATEGORY and not other.active
    same, _ = manager.turn(state, "Yes")
    assert same.draft.category_mention == "Cameras"
    picked, _ = manager.turn(other, "Shoes")
    assert picked.draft.category_mention == "Shoes"


@pytest.mark.parametrize("command", ["start over", "סיימתי", "בוא נתחיל מההתחלה", "I'm done"])
def test_reset_overrides_confirmation(manager, command):
    manager.model.set_structured_response(ExtractedFields, ExtractedFields(category_mention="Cam"))
    state, _ = play(manager, "Cameras", "Overview", "How is Cam?")
    assert state.stage == Stage.CONFIRM
    cleared, _ = manager.turn(state, command)
    assert cleared == Session()
    for text in ("yes", "go back"):
        after, answer = manager.turn(cleared, text)
        assert after == Session() and answer.snapshot is None


def test_semantic_command_and_independent_question(manager):
    manager.model.set_structured_response(
        ExtractedFields,
        ExtractedFields(action="query", category_mention="Shoes", analysis="overview"),
    )
    state, _ = play(
        manager, "Cameras", "Trends", "last week", "Germany", "Show the latest for Shoes"
    )
    assert state.active.category_mention == "Shoes"
    assert state.active.site_mention == "US" and state.active.date_range is None
    manager.model.set_structured_response(
        ExtractedFields,
        ExtractedFields(action="reset", category_mention="Shoes", date_phrase="invalid"),
    )
    assert manager.turn(state, "Can we wipe the slate clean?")[0] == Session()
    assert manager.model.structured_call_counts[ExtractedFields] == 2


def test_thirty_turns_two_sessions(manager):
    first, _ = play(manager, "Cameras", "Overview")
    second, _ = play(manager, "Shoes", "Overview")
    for i in range(15):
        first, _ = manager.turn(first, "Germany" if i % 2 else "US")
        second, _ = manager.turn(second, "Canada")
        assert first.active.category_mention == "Cameras" and first.active.site_mention != "Canada"
        assert second.active.category_mention == "Shoes"
    for _ in range(15):
        first, _ = manager.turn(first, "help")
        second, _ = manager.turn(second, "help")
    draft, _ = manager.turn(first, "Compare")
    assert manager.turn(draft, "Cancel")[0] == first
    assert manager.turn(second, "New category")[0].active is None
    assert first.active.category_mention == "Cameras"


def test_compare_two_typed_periods(manager):
    state, result = play(manager, "Cameras", "Compare", "last 7 days", "last 14 days")
    assert result.comparisons[0].absolute_delta == 3.5
    assert state.stage == Stage.RESULTS
    assert not manager.model.structured_call_counts
