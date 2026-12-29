"""Resume one unresolved category choice without interpreting 'yes' as a query."""

from dataclasses import dataclass

from category_insights.domain.models import Category, CategoryMatch, QueryIntent

_ACCEPT = {"confirm", "confirmed", "yes", "yes please", "y", "ok", "correct", "כן", "מאשר"}
_REJECT = {"no", "nope", "n", "לא"}


@dataclass(frozen=True)
class PendingCategory:
    intent: QueryIntent
    site_id: int
    suggestion: CategoryMatch | None


def prompt(name: str) -> str:
    return f"Did you mean {name!r}? I'm not fully sure — please confirm or rephrase."


def resolve_reply(
    reply: str, previous: str, categories: list[Category], pending: PendingCategory | None
) -> str | None:
    """Return a catalog name, an empty string to ask again, or None for a fresh query."""
    answer = reply.strip().casefold().rstrip(".!?").strip()
    if answer in _REJECT:
        return ""
    if answer in _ACCEPT:
        # Text-only MCP clients supply the prior assistant message. Never parse
        # arbitrary quoted text as a category or trust a stale suggestion ID.
        choices = [c for c in categories if previous == prompt(c.name)]
        if pending:
            choices = [
                c
                for c in choices
                if pending.suggestion and c.category_id == pending.suggestion.category_id
            ]
        return choices[0].name if len(choices) == 1 else ""
    if not answer:
        return ""
    exact = [c for c in categories if c.name.casefold() == answer]
    matches = exact or [c for c in categories if answer in {a.casefold() for a in c.aliases}]
    if len(matches) > 1:
        return ""
    return matches[0].name if matches else None
