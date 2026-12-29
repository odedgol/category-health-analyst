"""Show available operations without querying a model or inheriting a category."""

import re

from category_insights.metrics import METRICS
from category_insights.sites import SITES

_HELP = {
    "hi",
    "hello",
    "hey",
    "help",
    "/help",
    "what can you do",
    "what can you do for me",
    "what can you help with",
    "how can you help",
    "how can you help me",
    "what are your capabilities",
    "what can i ask",
    "show examples",
    "capabilities",
    "שלום",
    "היי",
    "הי",
    "עזרה",
    "מה אתה יודע לעשות",
    "מה אתה יכול לעשות",
    "מה את יודעת לעשות",
    "מה את יכולה לעשות",
    "מה אפשר לשאול",
    "מה היכולות שלך",
}


def is_help(message: str) -> bool:
    words = re.sub(r"\bu\b", "you", message.casefold())
    normalized = " ".join(re.sub(r"[?!.,¿؟]+", " ", words).split())
    return normalized in _HELP or message.strip() == "?"


def capabilities() -> str:
    names = ", ".join(metric.display_name for metric in METRICS)
    sites = ", ".join(site.name for site in SITES)
    return (
        "**I can help you explore category health.**\n\n"
        "- **Overview** · See the latest available numbers.\n"
        "- **Trends** · Track a metric over a date range.\n"
        "- **Compare** · Check how two periods differ.\n"
        "- **Investigate** · Find notable changes and relevant notes when available.\n\n"
        f"**Metrics** · {names}\n\n**Markets** · {sites}\n\n"
        "Enter a category to choose an analysis, or ask a full question. "
        "For example, “Compare image count for Women's Running Shoes in the US "
        "this week vs last week.”"
    )
