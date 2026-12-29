from datetime import date

import pytest

from category_insights.agent.graph import build_graph, run_turn
from category_insights.agent.intent_extraction import ExtractedFields
from category_insights.domain.models import Category, CategoryMatch
from category_insights.settings import Settings
from tests.test_graph import _build_adapters, _FixedResolverIndex, _handlers

SHOES = "Women's Running Shoes"
QUESTION = "what about Woman Running Shoes?"
TODAY = date(2026, 1, 10)


@pytest.fixture
def conversation(seeded_repository, fake_chat_model, chroma_client, fake_embedding_function):
    seeded_repository.insert_categories([Category(category_id=3, name=SHOES, aliases=[])])
    fake_chat_model.set_structured_response(
        ExtractedFields,
        ExtractedFields(
            category_mention="Woman Running Shoes",
            metric_keys=["image_count"],
            date_phrase="this week",
        ),
    )
    adapters = _build_adapters(
        seeded_repository, fake_chat_model, chroma_client, fake_embedding_function
    )
    match = CategoryMatch(category_id=3, name=SHOES, score=0.6, confidence="medium")
    graph = build_graph(adapters, _handlers(_FixedResolverIndex(match)), Settings())
    first = run_turn(graph, QUESTION, now=TODAY)
    assert first.clarification_required and SHOES in first.text
    return graph, first, [("user", QUESTION), ("assistant", first.text)]


def test_history_only_confirm(conversation):
    graph, _, history = conversation
    result = run_turn(graph, "confirm", history=history, now=TODAY)
    assert not result.clarification_required
    assert SHOES in result.text


def test_saved_confirmation_preserves_dates_and_does_not_reprompt(conversation, fake_chat_model):
    graph, first, history = conversation
    for reply in ("confirm", "YES!", "כן"):
        result = run_turn(graph, reply, history=history, pending=first.pending)
        assert result.pending is None
        assert not result.clarification_required
        assert list(result.metric_series) == ["image_count"]
    assert fake_chat_model.structured_call_counts[ExtractedFields] == 1


def test_decline_then_correct_keeps_the_original_week(conversation):
    graph, first, history = conversation
    declined = run_turn(graph, "no", history=history, pending=first.pending)
    assert declined.clarification_required and declined.pending.suggestion is None
    assert not declined.metric_series
    history.extend([("user", "no"), ("assistant", declined.text)])
    result = run_turn(graph, "alias-a", history=history, pending=declined.pending)
    assert result.pending is None
    assert result.metric_series["image_count"][0].date == date(2026, 1, 5)
    assert "Test Category A" in result.text


def test_no_cross_session_choice(conversation):
    graph, first, _ = conversation
    other = run_turn(graph, "confirm", now=TODAY)
    assert other.clarification_required
    assert first.pending is not None


@pytest.mark.parametrize("action", ["button", "typed", "correct"])
def test_ui_confirmation(
    action, seeded_repository, fake_chat_model, chroma_client, fake_embedding_function, monkeypatch
):
    from streamlit.testing.v1 import AppTest

    from category_insights import bootstrap

    adapters = _build_adapters(
        seeded_repository, fake_chat_model, chroma_client, fake_embedding_function
    )
    monkeypatch.setattr(bootstrap, "build_adapters", lambda settings: adapters)
    fake_chat_model.set_structured_response(
        ExtractedFields, ExtractedFields(category_mention="Category A")
    )
    app = AppTest.from_file("../src/category_insights/ui/app.py").run(timeout=30)
    try:
        assert not app.exception
        app.chat_input[0].set_value("How is Category A?").run()
        assert app.button[0].label == "Confirm category"
        if action == "typed":
            app.chat_input[0].set_value("confirm").run()
        elif action == "correct":
            app.button[1].click().run()
            assert "Which category" in app.session_state.messages[-1]["content"]
            app.chat_input[0].set_value("alias-a").run()
        else:
            app.button[0].click().run()
        assert not app.exception
        assert "Image count: 89" in app.session_state.messages[-1]["content"]
        assert not app.button
        assert len(app.session_state.messages) == (6 if action == "correct" else 4)
    finally:
        import streamlit as st

        st.cache_resource.clear()


def test_mcp_confirm_uses_catalog_and_returns_snapshot(
    monkeypatch, seeded_repository, fake_chat_model, chroma_client, fake_embedding_function
):
    from category_insights.mcp_server import server
    from tests.test_mcp_agent_entrypoint import _invoke

    adapters = _build_adapters(
        seeded_repository, fake_chat_model, chroma_client, fake_embedding_function
    )
    monkeypatch.setattr(server, "build_adapters", lambda settings: adapters)
    fake_chat_model.set_structured_response(
        ExtractedFields, ExtractedFields(category_mention="Category A")
    )
    agent = server.build_server()
    question = "Show Category A"
    first = _invoke(agent, {"question": question})
    assert first.clarification_required
    history = [
        {"role": "user", "content": question},
        {"role": "assistant", "content": first.text},
    ]
    result = _invoke(agent, {"question": "confirm", "history": history})
    assert not result.clarification_required
    assert result.snapshot.category_id == 1
    assert result.snapshot.metrics["image_count"] == 89
