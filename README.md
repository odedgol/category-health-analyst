# Category Insights Agent

A chatbot that lets a product manager ask natural-language questions about
e-commerce category health metrics — image counts, taxonomy alignment, and
missing-category flags, per category and per site — and get accurate,
trend-aware answers, including relative date ranges ("last week") and
grounded explanations of *why* a metric moved.

**Status:** all 6 planned sprints are complete — see
[`docs/FEATURES.md`](docs/FEATURES.md) for what's built and
[`docs/CHANGELOG.md`](docs/CHANGELOG.md) for sprint-by-sprint history.

## Engineering walkthrough

- [Conversation manager, demo and state transitions](docs/CONVERSATIONS.md)

- [System design and production trade-offs](docs/SYSTEM_DESIGN.md)
- [Component review against ten engineering principles](docs/ENGINEERING_REVIEW.md)
- [Load profiles, measurements and reproduction](benchmarks/README.md)

## Architecture at a glance

Hexagonal (ports & adapters): a `domain` layer defines the contracts
(`Protocol`s) and data shapes everything else depends on. `db`, `rag`, and
`mcp_server` are adapters implementing those contracts. `agent` is the
orchestration/logic layer — a LangGraph pipeline — that turns a question
into tool calls and a grounded answer. `ui` is the Streamlit presentation
layer. Full rationale in [`docs/DESIGN.md`](docs/DESIGN.md).

The agent calls the same MCP `Command` classes `mcp_server.server` exposes
directly, in-process — it doesn't go over the MCP transport to talk to
its own tools. The standalone MCP server exposes `ask_category_insights`,
which runs the same complete LangGraph pipeline as Streamlit, plus the
six existing direct tools for callers that already know the structured
operation they need. Natural-language requests should use the full-agent
tool, not bypass its resolution and clarification steps.

## Setup

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```bash
uv sync
cp .env.example .env
# then edit .env and set OPENAI_API_KEY
```

`.env.example` documents every setting — an OpenAI-compatible
`OPENAI_API_KEY` is the only one you need to change for a real run;
everything else (DB path, resolution/similarity thresholds, mock-data
seed) has a workable default.

Chat and Chroma share `OPENAI_API_KEY`. Run from the repository root. The shell
value takes precedence over `.env`. Restart the process after changing the key.
Existing indexes can be reopened without a reset or a separate Chroma key.

## Seed the mock data

Two independent seed steps — the metrics warehouse and the notes vector
index. The category-resolution vector index doesn't need a separate
step: it's small and rebuilt inline from the current category list every
time `build_adapters()` runs (see `bootstrap.py`).

```bash
uv run python -m scripts.seed_mock_data --reset      # DuckDB warehouse: categories + daily metrics
uv run python -m scripts.seed_notes_index --reset     # Chroma: category_notes vector collection
```

Both are idempotent-by-`--reset`: safe to rerun. `seed_mock_data.py`
takes `--days` (default 120) and `--seed` (defaults to the configured
`CATEGORY_INSIGHTS_MOCK_DATA_SEED`) if you want a different data shape.

## Run it

**Chat UI (Streamlit):**

```bash
uv run streamlit run src/category_insights/ui/app.py
```

### Explore the chat

The welcome panel lists the supported analyses, markets and metrics. Reopen it
with **What can I ask?** or type `what can u do?`, `help` or `עזרה`.
These shortcuts skip the graph. Chat keeps an outstanding category confirmation
or unfinished analysis available while showing help.

- Enter **Women's Running Shoes** to choose Overview, Trends, Compare or Investigate.
- For trends, choose a preset (7, 30 or 90 days) or enter dates.
- For comparisons, review the previous equal-length period or choose custom dates.
- Choose a market and any subset of metrics. An empty selection means all metrics.
- A complete request such as “Compare image count for Women's Running Shoes
  in Germany this week vs last week” runs directly.

The picker supplies typed inputs to the same graph. Guided investigations ask for a period. An investigation can look
for significant changes and retrieve notes. It cannot prove causation.

**MCP server**, for an external MCP client (Claude Desktop, the MCP
inspector) rather than the chat UI:

```bash
uv run python -m category_insights.mcp_server.server
```

The preferred MCP tool for natural-language requests is
`ask_category_insights(question, history=None)`. It returns the answer,
a `clarification_required` flag, and the same structured metric series,
comparisons or snapshot used by Streamlit. If clarification is required,
relay its text to the user, then call the tool with the user's reply and
the prior user/assistant messages (oldest first). Both entry points use
the last six preceding messages. History belongs to the caller; the MCP
server does not keep a shared conversation. The six low-level tools
remain available for structured requests and intentionally bypass the graph.

## Tests and linting

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

Tests never make a real network call — LLM calls go through a
`FakeChatModel` test double, and vector-store tests use a deterministic,
offline `FakeEmbeddingFunction` (see `tests/conftest.py`).
