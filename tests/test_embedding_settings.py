import os

import pytest
from chromadb.utils.embedding_functions import OpenAIEmbeddingFunction

from category_insights.rag.notes_store import get_or_create_notes_collection
from category_insights.settings import ConfigurationError, Settings
from category_insights.vectorstore import EmbeddingProvider, get_persistent_client


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("OPENAI_API_KEY", "CHROMA_OPENAI_API_KEY"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


def test_dotenv_reopens_legacy_collection_without_second_key(tmp_path, monkeypatch, mocker):
    mocker.patch("openai.OpenAI")
    monkeypatch.setenv("CHROMA_OPENAI_API_KEY", "legacy")
    legacy = OpenAIEmbeddingFunction(model_name="text-embedding-3-small")
    client = get_persistent_client(tmp_path / "index")
    notes = get_or_create_notes_collection(client, legacy)
    notes.add(ids=["a"], embeddings=[[1.0, 0.0]])
    monkeypatch.delenv("CHROMA_OPENAI_API_KEY")
    with pytest.raises(ValueError, match="CHROMA_OPENAI_API_KEY"):
        OpenAIEmbeddingFunction.build_from_config(legacy.get_config())

    (tmp_path / ".env").write_text("OPENAI_API_KEY=fixture-value\n")
    current = EmbeddingProvider(Settings()).get()
    assert current.get_config()["api_key_env_var"] == "OPENAI_API_KEY"
    assert "fixture-value" not in str(current.get_config())
    restored = OpenAIEmbeddingFunction.build_from_config(legacy.get_config())
    assert restored.api_key == "fixture-value"
    assert get_or_create_notes_collection(client, current).get()["ids"] == ["a"]


@pytest.mark.parametrize("key", ["", "  ", "sk-..."])
def test_missing_key_stops_before_reset(key, mocker):
    from scripts import seed_notes_index

    mocker.patch("sys.argv", ["seed_notes_index", "--reset"])
    mocker.patch.object(seed_notes_index, "Settings", return_value=Settings(openai_api_key=key))
    client = mocker.patch.object(seed_notes_index, "get_persistent_client")
    with pytest.raises(ConfigurationError, match="OPENAI_API_KEY"):
        seed_notes_index.main()
    client.assert_not_called()


def test_shell_key_wins_and_cannot_be_overwritten(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "host")
    (tmp_path / ".env").write_text("OPENAI_API_KEY=ignored\n")
    Settings().configure_embedding_environment()
    with pytest.raises(ConfigurationError, match="conflicts"):
        Settings(openai_api_key="other").configure_embedding_environment()
    assert os.environ["OPENAI_API_KEY"] == "host"
