"""Wire the local data, search and chat adapters at startup."""

from dataclasses import dataclass

from category_insights.agent.llm import ChatModelProvider
from category_insights.agent.site_resolution import LearnedSiteAliases
from category_insights.db.connection import connect
from category_insights.db.repository import DuckDbRepository
from category_insights.domain.ports import (
    CategoryResolverIndex,
    ChatModel,
    MetricsRepository,
    NoteRetriever,
)
from category_insights.rag.category_index import (
    ChromaCategoryResolverIndex,
    get_or_create_category_index_collection,
)
from category_insights.rag.notes_store import get_or_create_notes_collection
from category_insights.rag.retriever import ChromaNoteRetriever
from category_insights.settings import Settings
from category_insights.vectorstore import EmbeddingProvider, get_persistent_client


@dataclass(frozen=True)
class AdapterBundle:
    """Every real adapter the MCP server and the agent depend on.

    A single bundle rather than separate factory functions so `server.py`
    and `ui/app.py` construct everything in one call and pass the pieces
    they need onward — adding a new adapter later means adding one field
    here, not touching every call site.
    """

    repository: MetricsRepository
    note_retriever: NoteRetriever
    chat_model: ChatModel
    learned_site_aliases: LearnedSiteAliases
    category_resolver_index: CategoryResolverIndex


def build_adapters(settings: Settings) -> AdapterBundle:
    repository = DuckDbRepository(connect(settings.category_insights_db_path))
    notes, categories = _build_search(settings)
    categories.index(repository.list_categories())
    return AdapterBundle(
        repository=repository,
        note_retriever=notes,
        chat_model=ChatModelProvider(settings).get(),
        learned_site_aliases=LearnedSiteAliases(repository),
        category_resolver_index=categories,
    )


def _build_search(settings: Settings) -> tuple[NoteRetriever, CategoryResolverIndex]:
    embedding_function = EmbeddingProvider(settings).get()
    chroma_client = get_persistent_client(settings.category_insights_chroma_dir)
    notes_collection = get_or_create_notes_collection(chroma_client, embedding_function)
    note_retriever = ChromaNoteRetriever(
        notes_collection, min_similarity=settings.category_insights_note_min_similarity
    )

    category_collection = get_or_create_category_index_collection(chroma_client, embedding_function)
    category_resolver_index = ChromaCategoryResolverIndex(
        category_collection,
        high_threshold=settings.category_insights_resolution_high_threshold,
        medium_threshold=settings.category_insights_resolution_medium_threshold,
    )
    return note_retriever, category_resolver_index
