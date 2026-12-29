from datetime import date
from unittest.mock import Mock

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from category_insights import bootstrap
from category_insights.agent.graph import run_turn
from category_insights.agent.intent_extraction import ExtractedFields
from category_insights.agent.query_planner import plan_query
from category_insights.domain.models import CategoryMatch, DateRange, QueryIntent
from tests.test_graph import _build_adapters


@pytest.mark.parametrize(
    "message", ["what can u do?", "What can you do?", "hi", "מה אתה יכול לעשות?", "/help"]
)
def test_help_skips_graph_even_after_a_query(message):
    graph = Mock()
    result = run_turn(
        graph,
        message,
        history=[("user", "Women's Running Shoes"), ("assistant", "Image count: 794")],
    )
    graph.invoke.assert_not_called()
    assert "Compare" in result.text and "Image count" in result.text
    assert not result.snapshot and not result.metric_series and not result.comparisons


@pytest.fixture
def app(seeded_repository, fake_chat_model, chroma_client, fake_embedding_function, monkeypatch):
    adapters = _build_adapters(
        seeded_repository, fake_chat_model, chroma_client, fake_embedding_function
    )
    monkeypatch.setattr(bootstrap, "build_adapters", lambda settings: adapters)
    st.cache_resource.clear()
    try:
        yield AppTest.from_file("../src/category_insights/ui/app.py", default_timeout=20).run()
    finally:
        st.cache_resource.clear()


def test_welcome_and_help_after_snapshot(app, fake_chat_model):
    assert "Investigate" in app.markdown[0].value
    fake_chat_model.set_structured_response(
        ExtractedFields, ExtractedFields(category_mention="Test Category A")
    )
    app.chat_input[0].set_value("How is Test Category A?").run()
    assert app.session_state.messages[-1]["chart"] is not None
    app.chat_input[0].set_value("what can u do?").run()
    assert not app.exception
    answer = app.session_state.messages[-1]
    assert "Trends" in answer["content"] and answer["chart"] is None
    assert fake_chat_model.structured_call_counts[ExtractedFields] == 1


def test_picker_survives_help_and_runs_dates_without_llm(app, fake_chat_model):
    fake_chat_model.set_structured_response(
        ExtractedFields, ExtractedFields(category_mention="Test Category A")
    )
    app.chat_input[0].set_value("Test Category A").run()
    assert not app.exception
    assert app.session_state.messages[-1]["chart"] is None
    app.radio[0].set_value("trends").run()
    app.radio[1].set_value("Custom dates").run()
    app.date_input[0].set_value((date(2026, 1, 1), date(2026, 1, 8))).run()
    app.chat_input[0].set_value("help").run()
    assert app.radio[0].value == "trends"
    app.button[0].click().run()
    assert not app.exception
    assert "2026-01-08" in app.session_state.messages[-1]["content"]
    assert app.session_state.messages[-1]["chart"][0] == "line"
    assert not fake_chat_model.structured_call_counts


def test_help_preserves_pending_confirmation(app, fake_chat_model):
    fake_chat_model.set_structured_response(
        ExtractedFields, ExtractedFields(category_mention="Category A")
    )
    app.chat_input[0].set_value("How is Category A?").run()
    app.chat_input[0].set_value("what can u do?").run()
    app.chat_input[0].set_value("yes").run()
    assert "Image count: 89" in app.session_state.messages[-1]["content"]
    assert fake_chat_model.structured_call_counts[ExtractedFields] == 1


@pytest.mark.parametrize("mode", ["trends", "compare"])
def test_asks_only_for_missing_periods(mode):
    period = DateRange(start=date(2026, 1, 1), end=date(2026, 1, 5))
    intent = QueryIntent(analysis=mode, category_mention="Shoes", raw_question="Show shoes")
    state = dict(
        intent=intent,
        site_id=77,
        category_match=CategoryMatch(category_id=1, name="Shoes", confidence="high", score=1),
    )
    assert plan_query(state)["plan"].site_mention == "Germany"
    intent.date_range = period
    if mode == "compare":
        assert "clarification" in plan_query(state)
        intent.comparison_range = DateRange(start=date(2025, 12, 1), end=date(2025, 12, 5))
    assert plan_query(state) == {}


def test_semantic_help_ignores_stale_category_and_dates(app, fake_chat_model):
    fake_chat_model.set_structured_response(
        ExtractedFields,
        ExtractedFields(analysis="help", category_mention="Test Category A", date_phrase="unknown"),
    )
    app.chat_input[0].set_value("Walk me through your features please").run()
    assert not app.exception
    assert app.session_state.messages[-1]["help"]
    assert "Investigate" in app.session_state.messages[-1]["content"]
    assert app.session_state.messages[-1]["chart"] is None


def test_guided_compare_uses_previous_period(app, fake_chat_model):
    fake_chat_model.set_structured_response(
        ExtractedFields,
        ExtractedFields(
            analysis="compare", category_mention="Test Category A", metric_keys=["image_count"]
        ),
    )
    app.chat_input[0].set_value("Compare image counts in Test Category A").run()
    app.radio[0].set_value("Custom dates").run()
    app.date_input[0].set_value((date(2026, 1, 6), date(2026, 1, 10))).run()
    app.button[0].click().run()
    assert not app.exception
    assert "2026-01-01 to 2026-01-05" in app.session_state.messages[-2]["content"]
    assert app.session_state.messages[-1]["chart"][0] == "bar"


def test_compare_then_trends_then_investigate(app, fake_chat_model):
    # Simulate extraction stubbornly returning the previous comparison on every turn.
    fake_chat_model.set_structured_response(
        ExtractedFields,
        ExtractedFields(
            analysis="compare",
            category_mention="Test Category A",
            metric_keys=["image_count"],
            date_phrase="this week",
            comparison_phrase="last week",
        ),
    )
    app.chat_input[0].set_value("Compare Test Category A this week vs last week").run()
    assert "compare" in app.session_state.messages[-2]["content"].lower()
    app.chat_input[0].set_value("Trends").run()
    assert not app.exception
    assert "Which period" in app.session_state.messages[-1]["content"]
    assert app.session_state.messages[-1]["chart"] is None
    app.chat_input[0].set_value("Investigate").run()
    assert not app.exception
    assert "investigat" in app.session_state.messages[-1]["content"].lower()
    assert app.session_state.conversation.draft.analysis == "investigate"
    assert fake_chat_model.structured_call_counts[ExtractedFields] == 1


def test_switch_after_real_comparison_and_type_period(app, fake_chat_model, seeded_repository):
    from datetime import timedelta

    from category_insights.domain.models import Category, MetricPoint

    seeded_repository.insert_categories(
        [Category(category_id=3, name="Women's Running Shoes", aliases=[])]
    )
    seeded_repository.insert_metric_points(
        [
            MetricPoint(
                category_id=3,
                site_id=77,
                metric_key="image_count",
                date=date.today() - timedelta(days=day),
                value=150 - day,
            )
            for day in range(60)
        ]
    )
    fake_chat_model.set_structured_response(
        ExtractedFields,
        ExtractedFields(
            analysis="compare",
            category_mention="Women's Running Shoes",
            site_mention="Germany",
            metric_keys=["image_count"],
        ),
    )
    app.chat_input[0].set_value("Compare image count for Women's Running Shoes in Germany").run()
    app.radio[0].set_value("Last 30 days").run()
    app.button[0].click().run()
    assert app.session_state.messages[-1]["chart"][0] == "bar"
    app.chat_input[0].set_value("Trends").run()
    assert app.session_state.conversation.draft.comparison_range is None
    assert app.session_state.conversation.draft.site_mention == "Germany"
    app.chat_input[0].set_value("last 7 days").run()
    kind, frame = app.session_state.messages[-1]["chart"]
    assert kind == "line" and frame.shape == (7, 1)
    app.chat_input[0].set_value("Investigate").run()
    assert "Which period" in app.session_state.messages[-1]["content"]
    app.chat_input[0].set_value("last 30 days").run()
    assert "Investigation" in app.session_state.messages[-1]["content"]
    assert app.session_state.messages[-1]["chart"][1].shape == (30, 1)
    app.chat_input[0].set_value("Overview").run()
    assert "Image count: 150" in app.session_state.messages[-1]["content"]
    assert fake_chat_model.structured_call_counts[ExtractedFields] == 1
    assert not app.exception


def test_navigation_and_reset_preserve_visible_transcript(app, fake_chat_model):
    app.chat_input[0].set_value("Investigate").run()
    app.chat_input[0].set_value("Test Category A").run()
    assert "Which period" in app.session_state.messages[-1]["content"]
    app.chat_input[0].set_value("last week").run()
    assert app.session_state.conversation.active.analysis == "investigate"
    app.chat_input[0].set_value("What about Test Category B?").run()
    assert "Keep the same" in app.session_state.messages[-1]["content"]
    app.chat_input[0].set_value("Start over").run()
    assert not app.exception
    assert len(app.session_state.messages) == 10
    assert app.session_state.conversation.active is None
    assert not app.session_state.conversation.history
    assert not fake_chat_model.structured_call_counts
