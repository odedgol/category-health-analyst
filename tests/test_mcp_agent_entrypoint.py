"""Exercise the full-agent MCP tool using real graph logic and offline adapters."""

import asyncio

import chromadb
import pytest
from chromadb.api.types import EmbeddingFunction

from category_insights.agent.category_resolution import build_default_handlers
from category_insights.agent.graph import answer_question
from category_insights.agent.intent_extraction import ExtractedFields
from category_insights.db.repository import DuckDbRepository
from category_insights.mcp_server import server as server_module
from category_insights.mcp_server.server import AskCategoryInsightsOutput
from tests.conftest import FakeChatModel
from tests.test_graph import _build_adapters


def _invoke(server: server_module.MCPServer, arguments: dict) -> AskCategoryInsightsOutput:
    result = asyncio.run(server.call_tool("ask_category_insights", arguments))
    # The SDK can return structured content directly, together with text
    # content, or inside a CallToolResult.
    if isinstance(result, tuple):
        result = result[1]
    if isinstance(result, AskCategoryInsightsOutput):
        return result
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        return AskCategoryInsightsOutput.model_validate(structured)
    if isinstance(result, list):
        return AskCategoryInsightsOutput.model_validate_json(result[0].text)
    return AskCategoryInsightsOutput.model_validate(result)


def test_mcp_matches_direct_agent_answer(
    monkeypatch: pytest.MonkeyPatch,
    seeded_repository: DuckDbRepository,
    fake_chat_model: FakeChatModel,
    chroma_client: chromadb.ClientAPI,
    fake_embedding_function: EmbeddingFunction,
) -> None:
    adapters = _build_adapters(
        seeded_repository, fake_chat_model, chroma_client, fake_embedding_function
    )
    monkeypatch.setattr(server_module, "build_adapters", lambda settings: adapters)
    fake_chat_model.set_structured_response(
        ExtractedFields, ExtractedFields(category_mention="Test Category A")
    )
    question = "How is Test Category A doing?"
    expected = answer_question(
        question, adapters, build_default_handlers(adapters.category_resolver_index)
    )
    server = server_module.build_server()

    result = _invoke(server, {"question": question})

    assert result.text == expected.text
    assert result.snapshot == expected.snapshot
    assert result.snapshot is not None
    assert result.snapshot.metrics["image_count"] == 89
    assert result.metric_series == expected.metric_series
    assert result.comparisons == expected.comparisons
    assert not result.clarification_required


def test_mcp_clarification_and_follow_up(
    monkeypatch: pytest.MonkeyPatch,
    seeded_repository: DuckDbRepository,
    fake_chat_model: FakeChatModel,
    chroma_client: chromadb.ClientAPI,
    fake_embedding_function: EmbeddingFunction,
) -> None:
    adapters = _build_adapters(
        seeded_repository, fake_chat_model, chroma_client, fake_embedding_function
    )
    monkeypatch.setattr(server_module, "build_adapters", lambda settings: adapters)
    fake_chat_model.set_structured_response(
        ExtractedFields, ExtractedFields(category_mention="an entirely unrelated thing")
    )
    server = server_module.build_server()
    question = "How is an entirely unrelated thing doing?"

    first = _invoke(server, {"question": question})
    assert first.clarification_required
    assert first.snapshot is None
    assert "don't recognize" in first.text

    # Deliberately keep a stale LLM extraction. The graph uses the raw reply
    # when the preceding assistant message requested category clarification.
    history = [
        {"role": "user", "content": question},
        {"role": "assistant", "content": first.text},
    ]
    follow_up = _invoke(server, {"question": "Test Category A", "history": history})
    assert not follow_up.clarification_required
    assert follow_up.snapshot is not None
    assert follow_up.snapshot.category_id == 1

    # Without client-supplied history, another call cannot inherit that
    # conversation's clarification or category.
    independent = _invoke(server, {"question": "Test Category A"})
    assert independent.clarification_required
