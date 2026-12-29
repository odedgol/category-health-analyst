"""Semantic category search. This collection is separate from analyst notes."""

import chromadb
from chromadb.api.types import EmbeddingFunction

from category_insights.domain.models import Category, CategoryMatch

COLLECTION_NAME = "category_resolution_index"


class ChromaCategoryResolverIndex:
    """`CategoryResolverIndex` implementation backed by a Chroma collection.

    Embeds each category as its name plus its aliases joined into one
    document, so a semantic search matches the same words a human would
    use to describe the category. Confidence tiers are computed here, not
    by `SemanticSearchHandler` — this is the layer with the raw
    similarity score, the same split `ChromaNoteRetriever` draws for
    `min_similarity`.
    """

    def __init__(
        self, collection: chromadb.Collection, high_threshold: float, medium_threshold: float
    ) -> None:
        self._collection = collection
        self._high_threshold = high_threshold
        self._medium_threshold = medium_threshold

    def index(self, categories: list[Category]) -> None:
        if not categories:
            return
        self._collection.upsert(
            ids=[str(category.category_id) for category in categories],
            documents=[" ".join([category.name, *category.aliases]) for category in categories],
            metadatas=[
                {"category_id": category.category_id, "name": category.name}
                for category in categories
            ],
        )

    def search(self, mention: str, top_k: int = 3) -> list[CategoryMatch]:
        count = self._collection.count()
        if count == 0:
            return []

        results = self._collection.query(query_texts=[mention], n_results=min(top_k, count))
        metadatas = results["metadatas"][0]
        distances = results["distances"][0]

        matches: list[CategoryMatch] = []
        for metadata, distance in zip(metadatas, distances, strict=True):
            # Cosine space (configured when the collection is created): distance = 1 - similarity.
            score = 1.0 - distance
            if score >= self._high_threshold:
                confidence = "high"
            elif score >= self._medium_threshold:
                confidence = "medium"
            else:
                confidence = "low"
            matches.append(
                CategoryMatch(
                    category_id=int(metadata["category_id"]),
                    name=str(metadata["name"]),
                    score=score,
                    confidence=confidence,
                )
            )
        return matches


def get_or_create_category_index_collection(
    client: chromadb.ClientAPI, embedding_function: EmbeddingFunction
) -> chromadb.Collection:
    """Return the `category_resolution_index` collection, creating it (cosine space) if absent."""
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=embedding_function,
        metadata={"hnsw:space": "cosine"},
    )
