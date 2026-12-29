"""Build the extraction prompt without calling a provider."""

from datetime import date

from category_insights.metrics import METRICS

ConversationTurn = tuple[str, str]
"""One (role, content) pair, role being `"user"` or `"assistant"`."""


def build_extraction_prompt(question: str, now: date, history: list[ConversationTurn]) -> str:
    metric_list = "\n".join(f"- {metric.key}: {metric.description}" for metric in METRICS)
    history_section = ""
    if history:
        transcript = "\n".join(f"{role}: {content}" for role, content in history)
        history_section = (
            "Conversation so far (oldest first). Read the latest message as a "
            "continuation of it, not a standalone question — most importantly, "
            "if the assistant's last message asked a clarifying question or said "
            "it didn't recognize/couldn't determine something (a category, a "
            "metric, a date), and the latest message supplies that missing or "
            "corrected value, USE THE LATEST MESSAGE'S VALUE. It overrides "
            "anything said or guessed earlier in the conversation, even the "
            "user's own first message — the earlier guess was wrong or "
            "incomplete, that's why the assistant asked again. Never keep an "
            "earlier value the latest message is actively correcting.\n"
            f"{transcript}\n\n"
        )
    return (
        "Extract structured fields describing the user's *overall* intent for "
        "this category-health question. Leave a field null/empty when neither "
        "the latest message nor the conversation context supplies it — never "
        "guess.\n\n"
        f"Today's date is {now.isoformat()}.\n\n"
        f"{history_section}"
        "A new analysis mode replaces the previous operation. Do not carry old "
        "comparison dates into trends, overview or investigation. Keep the subject "
        "unless the user changes it.\n"
        "Fields:\n"
        "- action: query for a self-contained question (use only its explicit filters), "
        "follow_up for a continuation, reset to forget context, finish to end analysis, "
        "new_category to request a different category, ambiguous when the topic is unclear, "
        "cancel to abandon a pending step or back to restore previous results. "
        "Use the latest message, in any language. If a category changes never copy old filters.\n"
        "- analysis: help for greetings or requests about your capabilities in any language. "
        "Help takes priority over historical categories and dates. Use choose "
        "for a bare category with no requested operation, "
        "overview for a snapshot, trends for a time series, compare for two periods, "
        "investigate for why questions. Keep missing periods null. A category supplied "
        "as a clarification keeps the original operation. Otherwise leave null.\n"
        "- category_mention: the product category being asked about, in the "
        "user's own words, or null.\n"
        "- site_mention: the site/region mentioned (e.g. a country name), or "
        "null.\n"
        "- metric_keys: zero or more of these known metrics, matched by "
        f"meaning (return the key, not the display name):\n{metric_list}\n"
        "- date_phrase: the time period being asked about, in the user's own "
        'words (e.g. "last week", "this month"), or null.\n'
        "- comparison_phrase: a second time period to compare against, in "
        "the user's own words, or null if this isn't a comparison.\n"
        "- wants_explanation: true if the user is asking *why* something "
        "happened, not just what the numbers are.\n\n"
        f"Latest message: {question!r}"
    )
