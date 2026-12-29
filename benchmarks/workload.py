"""Real analytics and graph execution with deterministic substitutes for external services."""

from contextlib import contextmanager
from datetime import date, timedelta
from time import sleep

import duckdb

from category_insights.agent.category_resolution import build_default_handlers
from category_insights.agent.graph import answer_question, build_graph, run_turn
from category_insights.agent.intent_extraction import ExtractedFields
from category_insights.agent.site_resolution import LearnedSiteAliases
from category_insights.bootstrap import AdapterBundle
from category_insights.db.connection import bootstrap_schema
from category_insights.db.repository import DuckDbRepository
from category_insights.domain.models import Category, MetricPoint, NoteChunk
from category_insights.settings import Settings

TODAY = date(2026, 1, 14)
CASES = ("snapshot", "history", "comparison", "explanation", "clarify")


class ScriptedModel:
    """The driver selects the intent. Unknown LLM calls fail the scenario."""

    def __init__(self, delay_ms: float):
        self.delay = delay_ms / 1000
        self.case = ""

    def with_structured_output(self, schema):
        if schema is not ExtractedFields:
            raise ValueError("Unexpected model fallback")
        return self

    def invoke(self, messages):
        if self.delay:
            sleep(self.delay)
        return ExtractedFields(
            category_mention=None if self.case == "clarify" else "Cameras",
            metric_keys=["image_count"],
            date_phrase="this week"
            if self.case in ("history", "comparison", "explanation")
            else None,
            comparison_phrase="last week" if self.case == "comparison" else None,
            wants_explanation=self.case == "explanation",
        )


class LocalNotes:
    def retrieve_category_notes(self, category_id, query, top_k=3):
        return [NoteChunk(category_id=category_id, date=TODAY, body="Fixture note", score=1)]


class UnusedSearch:
    def search(self, mention, top_k=3):
        raise ValueError("Exact category should bypass search")


def seed(connection):
    bootstrap_schema(connection)
    repo = DuckDbRepository(connection)
    repo.insert_categories([Category(category_id=1, name="Cameras", aliases=[])])
    repo.insert_metric_points(
        [
            MetricPoint(
                category_id=1,
                site_id=0,
                metric_key="image_count",
                date=TODAY - timedelta(days=i),
                value=100 - i,
            )
            for i in range(14)
        ]
    )
    return repo


@contextmanager
def offline_runtime(delay_ms: float):
    with duckdb.connect(":memory:", config={"threads": 1}) as connection:
        repo = seed(connection)
        model = ScriptedModel(delay_ms)
        adapters = AdapterBundle(
            repository=repo,
            note_retriever=LocalNotes(),
            chat_model=model,
            learned_site_aliases=LearnedSiteAliases(repo),
            category_resolver_index=UnusedSearch(),
        )
        handlers = build_default_handlers(adapters.category_resolver_index)
        settings = Settings(_env_file=None, category_insights_unexpected_delta_threshold=10)
        yield adapters, handlers, settings


@contextmanager
def workload(mode: str, delay_ms: float):
    with offline_runtime(delay_ms) as (adapters, handlers, settings):
        model = adapters.chat_model
        graph = build_graph(adapters, handlers, settings) if mode == "reuse" else None

        def run(case: str) -> bool:
            model.case = case
            if graph is None:
                result = answer_question(case, adapters, handlers, settings, now=TODAY)
            else:
                result = run_turn(graph, case, now=TODAY)
            return matches(case, result)

        yield run


def matches(case, result) -> bool:
    if not result.text or result.clarification_required != (case == "clarify"):
        return False
    if ("Fixture note" in result.text) != (case == "explanation"):
        return False
    if case == "snapshot":
        return result.snapshot is not None and result.snapshot.metrics["image_count"] == 100
    if case == "comparison":
        return len(result.comparisons) == 1 and result.comparisons[0].absolute_delta == 5
    if case == "clarify":
        return not (result.snapshot or result.comparisons or result.metric_series)
    return [item.value for item in result.metric_series["image_count"]] == [98, 99, 100]
