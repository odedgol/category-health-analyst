"""Try exact, alias, substring and semantic matches in that order."""

from typing import Protocol

from category_insights.domain.models import Category, CategoryMatch
from category_insights.domain.ports import CategoryResolverIndex


class CategoryResolutionHandler(Protocol):
    """One step in the chain: resolve `mention`, or defer to the next handler."""

    def handle(self, mention: str, categories: list[Category]) -> CategoryMatch | None:
        """Return a match, or `None` to let the next handler in the chain try."""
        ...


class ExactNameHandler:
    """Matches `mention` against a category's display name, case-insensitively."""

    def handle(self, mention: str, categories: list[Category]) -> CategoryMatch | None:
        normalized = mention.strip().lower()
        for category in categories:
            if category.name.lower() == normalized:
                return CategoryMatch(
                    category_id=category.category_id,
                    name=category.name,
                    score=1.0,
                    confidence="high",
                )
        return None


class AliasHandler:
    """Matches `mention` against a category's aliases, case-insensitively."""

    def handle(self, mention: str, categories: list[Category]) -> CategoryMatch | None:
        normalized = mention.strip().lower()
        for category in categories:
            if normalized in (alias.lower() for alias in category.aliases):
                return CategoryMatch(
                    category_id=category.category_id,
                    name=category.name,
                    score=1.0,
                    confidence="high",
                )
        return None


class SubstringHandler:
    """Matches when `mention` and a name/alias share one as a substring of the other.

    Among every substring match, picks the tightest one — the candidate
    whose length is closest to `mention`'s, in either direction, is the
    most specific match and least likely to be a coincidence.
    """

    def handle(self, mention: str, categories: list[Category]) -> CategoryMatch | None:
        normalized = mention.strip().lower()
        best_score = 0.0
        best_category: Category | None = None
        for category in categories:
            for candidate in (category.name, *category.aliases):
                candidate_lower = candidate.lower()
                if normalized not in candidate_lower and candidate_lower not in normalized:
                    continue
                shorter = min(len(normalized), len(candidate_lower))
                longer = max(len(normalized), len(candidate_lower))
                score = shorter / longer if longer else 0.0
                if score > best_score:
                    best_score, best_category = score, category

        if best_category is None:
            return None
        return CategoryMatch(
            category_id=best_category.category_id,
            name=best_category.name,
            score=best_score,
            confidence="medium",
        )


class SemanticSearchHandler:
    """Falls back to embedding similarity for a mention with no literal text overlap."""

    def __init__(self, resolver_index: CategoryResolverIndex) -> None:
        self._resolver_index = resolver_index

    def handle(self, mention: str, categories: list[Category]) -> CategoryMatch | None:
        matches = self._resolver_index.search(mention, top_k=1)
        return matches[0] if matches else None


def build_default_handlers(
    resolver_index: CategoryResolverIndex,
) -> list[CategoryResolutionHandler]:
    """The standard 4-handler chain, in resolution order."""
    return [
        ExactNameHandler(),
        AliasHandler(),
        SubstringHandler(),
        SemanticSearchHandler(resolver_index),
    ]


def resolve_category(
    mention: str, categories: list[Category], handlers: list[CategoryResolutionHandler]
) -> CategoryMatch | None:
    """Try each handler in order; return the first match, or `None` if every handler fails.

    With `SemanticSearchHandler` last in the chain, `None` only happens
    when its index is empty (no categories to search at all) — given any
    categories, it always returns *some* candidate, however low its
    confidence. A non-`"high"`-confidence result is a legitimate outcome
    for the caller to turn into a clarifying question, not a failure this
    function retries or discards.
    """
    for handler in handlers:
        match = handler.handle(mention, categories)
        if match is not None:
            return match
    return None
