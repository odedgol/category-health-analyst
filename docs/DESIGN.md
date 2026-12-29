# Design

Architecture and design-pattern decisions for the Category Insights Agent,
recorded as they're made — this file grows sprint by sprint, it isn't
written after the fact.

## Reading the question workflow

Start with [run_turn and build_graph](../src/category_insights/agent/graph.py).
The UI and MCP compile once per runtime and pass fresh inputs to `run_turn`.
The one-shot `answer_question` wrapper remains available. The graph shows the order of
work. The routing functions below it decide whether to clarify or enrich an answer.

```mermaid
flowchart TD
    Start{Help shortcut?} -->|Yes| Help[Show capabilities]
    Start -->|No| Q
    Q{Pending category reply?} -->|New question| A[Extract intent]
    Q -->|Confirm or correct| R[Check choice against catalog]
    R -->|Valid| S[Resume original request]
    S --> B
    R -->|Declined or stale| D
    A --> B[Resolve site]
    B --> C[Resolve category]
    C -->|Uncertain| D[Ask for clarification]
    A -->|Help intent| Help
    C -->|Confident| Plan{Enough details?}
    Plan -->|No| Pick[Request analysis or dates]
    Pick -->|Typed picker values| B
    Plan -->|Yes| E[Check for an undated change]
    E -->|Conflicting dates| D
    E -->|Ready| F[Fetch comparison, history or snapshot]
    F -->|Explanation or large delta| G[Retrieve notes]
    F -->|Otherwise| H[Format answer]
    G --> H
```

| When changing | Start in |
| --- | --- |
| Conversation input, site resolution or final presentation | `agent/conversation_steps.py` |
| Confidence rules and handling corrections | `agent/category_step.py` |
| Selecting comparison windows around a change | `agent/change_step.py` |
| Selecting the query and collecting evidence | `agent/metric_step.py` |
| The state passed between steps or the client result | `agent/workflow_state.py` |

Steps accept the current state and return only their updates. Keep routing in
the graph and dependencies in the step constructors. The existing category
handler chain resolves names. The existing MCP commands handle data access
in process. A comparison with one missing metric keeps the other results.

To change a rule, test the step directly in `tests/test_workflow_steps.py`,
then verify the full conversation in `tests/test_graph.py` and the MCP entry
point in `tests/test_mcp_agent_entrypoint.py`.

## Sprint 0 — bootstrap

- Repository initialized with a `main` branch; each subsequent layer is
  built on a `sprint/0N-<name>` feature branch and merged with
  `git merge --no-ff` after review, so sprint history stays visible.
- CI (`.github/workflows/ci.yml`) runs `ruff check`, `ruff format --check`,
  and `pytest` on every push to `main` or a `sprint/*` branch.
- Architecture is hexagonal (ports & adapters): `domain/` defines
  `Protocol` contracts and Pydantic models with zero I/O; `db/`, `rag/`,
  and `mcp_server/` are adapters implementing those contracts; `agent/` is
  the orchestration/logic layer; `ui/` is presentation. See the plan file
  for the full layer map and rationale for each design pattern used
  (Chain of Responsibility, Command, Provider, Factory, dependency
  injection) — summarized here as each layer lands.

## Sprint 1 — domain contracts + metric registry

- `domain/models.py` and `domain/ports.py` have zero I/O and zero
  framework imports beyond `pydantic`, `typing`, and the `langchain_core`
  message/runnable types needed to type `ChatModel`'s signature (not to
  call it) — the domain layer can be read and reasoned about without
  knowing DuckDB, Chroma, or LangGraph exist.
- All four ports (`MetricsRepository`, `NoteRetriever`,
  `CategoryResolverIndex`, `ChatModel`) are `typing.Protocol` — structural
  typing, so adapters and test fakes satisfy them without inheriting from
  anything. This is the DI seam: every adapter is constructed once and
  passed in as one of these protocols, never imported directly by a
  consumer.
- `CategorySnapshot.metrics` is a `dict[str, float]` keyed by metric key,
  not one field per metric — adding a metric to the registry never
  requires a domain model change (Open/Closed).
- `NoteChunk` is split from `Note` (adds `score`, present only after
  retrieval) rather than giving `Note` an always-empty `score` field.
- `compare_periods` convention fixed here to avoid ambiguity downstream:
  `period_a` = earlier/baseline, `period_b` = later/comparison,
  `pct_delta = (value_b - value_a) / value_a`.
- `TrendDirection` uses `enum.StrEnum` (not `class X(str, Enum)`) per
  ruff's `UP042`.

## Sprint 2 — DB layer + mock data

- **Injection-safety story:** every caller-supplied *value* (category id,
  date) reaches SQL only via a `?` placeholder. `metric_key` is the one
  exception — it becomes a *column name*, and SQL has no placeholder
  syntax for identifiers. The safe pattern for that case is an allowlist
  check: `get_metric(metric_key)` (backed by the fixed `METRICS` registry)
  runs before the key ever touches a query string, raising `KeyError`
  immediately for anything not in the registry. `db/connection.py`'s
  schema DDL uses the same allowlist (`METRICS`) to build column
  definitions — also safe, since that registry is fixed at import time,
  never derived from a request. `ruff`'s `S608` (possible SQL injection)
  fires on both of these legitimate cases; each is annotated with a
  `# noqa: S608` plus a comment explaining why, rather than disabled
  globally.
- `insert_categories`/`insert_metric_points` are on `DuckDbRepository`
  but deliberately **not** part of the `MetricsRepository` protocol — the
  agent and MCP tools only ever read, so write access isn't part of the
  contract they depend on. Only `mock_data.py`'s seed path uses them,
  and it depends on the concrete `DuckDbRepository` class for that reason.
- `compare_periods` raises `MetricDataUnavailableError` (not a silent
  `NULL`-derived NaN) when a period has no data — an expected, answerable
  condition the agent is expected to catch at its boundary and turn into
  an honest "I don't have data for that" response.
- Mock data generation is a pure function of `(fixtures, days, end_date,
  seed)` — no I/O beyond reading the fixture YAML — so it's fully unit
  tested without a database. `scripts/seed_mock_data.py` is the only
  place that wires generation to persistence, and it does so by calling
  `DuckDbRepository` methods, never raw SQL.
- Each injected event applies its full magnitude starting on its
  configured day, then linearly recovers a fraction of itself over a
  recovery window and stays at that partial offset — a dip that's
  findable both immediately ("did X drop last week?") and later ("why is
  X still not back to normal?"), without ever fully healing.

## Sprint 3 — RAG layer

- **Category filter before similarity, not after:** `ChromaNoteRetriever`
  passes `where={"category_id": category_id}` into Chroma's own `query()`
  call, so the ANN search itself never considers another category's
  chunks — this is not a post-hoc Python filter over a larger result set.
  `test_retrieve_filters_by_category_id_before_similarity` proves it: a
  more textually similar note in a different category never leaks in.
- **Test isolation surprised us:** `chromadb.EphemeralClient()` with
  default settings shares an internal system cache across calls within
  one process — a collection built in one test was still visible (with
  its data) in the next, since both got the same in-memory system. Fixed
  by constructing the client with `allow_reset=True` and calling
  `.reset()` in the `chroma_client` fixture. Logged as an example of a
  library behavior that isn't obvious from its name — "Ephemeral" reads
  as "isolated," but isolation had to be forced explicitly.
- **`FakeEmbeddingFunction` subclasses Chroma's `EmbeddingFunction`**
  rather than just duck-typing its `__call__` — Chroma's runtime calls
  `.embed_query()` and `.name()` internally, and `embed_query`'s default
  implementation only exists if you actually inherit from the Protocol
  class (a Protocol can serve as a concrete base, not just a structural
  check). This fake never makes a network call or downloads a model, so
  RAG tests stay fast and fully offline.
- **Manual verification used a real local embedding model**
  (`chromadb`'s bundled all-MiniLM-L6-v2 ONNX model), not the test fake —
  no `OPENAI_API_KEY` was available in this environment. This exercises
  every line of production code except `EmbeddingProvider`'s OpenAI call
  itself; the README will flag that seeding the real index needs a key.
- Chunking (`chunk_note_body`) splits on sentence boundaries only past
  400 characters — every note in the curated corpus is short enough to
  stay a single chunk, matching the spec's "most will be one chunk."

## Sprint 4 — MCP server

- **Agent-to-tool call path: in-process, not a live MCP transport.**
  `agent/graph.py` (Sprint 5) will call the Command classes in
  `mcp_server/tools.py` directly, using the same `AdapterBundle`
  constructed once at startup — it will not spawn or talk to
  `server.py` over stdio/HTTP. Rationale: `tools.py`/`server.py` were
  already split specifically so the tool logic is callable and testable
  without a transport; the real hexagonal boundary that matters is the
  domain ports, not the MCP wire format, and `mcp_server/tools.py` is
  itself just a thin adapter over those ports — same as a web app calling
  its own service layer instead of round-tripping through its own REST
  API. `server.py` stays fully runnable standalone
  (`uv run python -m category_insights.mcp_server.server`) for real
  external MCP clients (Claude Desktop, the MCP inspector), and is
  exercised by the same manual `call_tool` checks below.
- **`MetricKey` validates at input-model construction, not inside
  `execute()`.** An `Annotated[str, AfterValidator(...)]` type in
  `metrics.py`, reused by every tool input that takes a metric key —
  `GetMetricHistoryInput(metric_key="bogus")` raises `ValidationError`
  immediately, before a command, a repository, or SQL is ever involved.
  One validator, defined once, rather than re-checking in each command.
- **`MetricDataUnavailableError` is left to propagate** from
  `CompareMetricPeriodsCommand`, not caught and re-wrapped — there's
  nothing a generic catch-and-reraise here would add. The agent (Sprint
  5) is the layer that's expected to catch it and compose an honest
  answer, since only it has the context (the user's question) to decide
  how to phrase "no data for that."
- **Manually verified through the real MCP transport**, not just direct
  `.execute()` calls: `build_server()` registers all 6 tools;
  `server.call_tool(...)` against a seeded DB returned correct data for
  `list_categories`, `get_metric_history`, and `compare_metric_periods`.
  `search_category_notes` was confirmed correctly wired end-to-end but
  could only be exercised up to a real (expected) 401 from OpenAI, since
  this environment has no `OPENAI_API_KEY` — constructing
  `OpenAIEmbeddingFunction` requires a non-empty key even to build the
  collection, which is chromadb's own validation, not a gap in this
  codebase.

## Schema rework: real fields, multi-site

- The original 9 metrics (`image_coverage_pct`, `taxonomy_alignment_pct`,
  etc.) were invented percentages. Replaced with the fields a real
  category-health feed actually tracks — `image_count`,
  `aligned_tax_count`, `not_aligned_tax_count`, `missing_category_exists`
  — based on direct feedback from real production experience with this
  kind of data. Fewer, more concrete fields; nothing invented for
  variety's sake.
- **`site_id` is a real dimension of the daily metrics, not a label.**
  `category_daily_metrics` is keyed by `(category_id, site_id, date)` —
  the same category has different numbers per region, exactly like a
  real multi-region catalog. `categories` itself stays site-independent
  (a category is the same conceptual grouping everywhere; only its daily
  numbers differ by site).
- **Site resolution is deliberately *not* a Chain of Responsibility.**
  `sites.resolve_site()` is one plain function doing exact/alias
  matching over a fixed 5-entry registry. `agent.category_resolution`'s
  4-handler chain earns its keep because categories are an open-ended,
  aliased, fuzzy-matchable set; sites are a small closed list where a
  chain would be ceremony without benefit — reusing the same machinery
  everywhere "because it's the pattern already in the codebase" is
  exactly the kind of over-application this project is trying to avoid.
- **Site ids are eBay's real SiteID values** (developer.ebay.com's
  SiteID-to-GlobalID reference: US=0, Canada=2, UK=3, Australia=15,
  Germany=77), not an invented 0/1/2/3 scheme — a real, checkable
  numbering is more honest mock data.
- `missing_category_exists` is a 0/1 flag stored as the same `DOUBLE`
  column type as every other metric (so it fits the existing schema/
  formatting machinery unchanged) rather than a separate boolean column
  — `TrendDirection`/arrow/delta logic all still apply correctly to it
  unmodified (0 → 1 is `↑`/"worsened" for a lower-is-better metric).
- This rework touched every layer built so far (domain models, DB schema
  and queries, mock-data generation, the 2 fixture YAMLs, 3 MCP tool
  inputs) rather than being isolated to one file — a reminder that the
  metric/site shape is a foundational decision worth getting right
  before building much on top of it, not a detail to defer.

## Self-learning site resolution

- **`match_known_site` returns `None` on failure; `resolve_site` still
  defaults.** Splitting these apart (rather than adding a `strict: bool`
  flag to one function) is what lets
  `agent.site_resolution.resolve_site_with_learning` tell "the static
  registry didn't match" apart from "nothing at all was said" — those
  are different situations (one is worth asking an LLM about, the other
  isn't) that a single boolean-return function would conflate.
- **An uncertain LLM answer is never cached.** `SiteClassification.site_id
  = None`, or a `site_id` the model returns that isn't actually in
  `SITES_BY_ID` (never trusted blindly — always re-checked against the
  registry), both fall back to the default *without* writing to
  `learned_site_aliases`. Caching a wrong or "no answer" guess would
  permanently lock in a bad mapping — worse than asking the LLM again
  next time the same phrase comes up.
- **`--reset` (in `seed_mock_data.py`) does not touch
  `learned_site_aliases`.** Categories and metrics are mock data, fully
  regenerable from the seed; learned aliases are real accumulated value
  from real questions asked, not mock data, and wiping them on every
  reset would defeat the point of learning them at all.
- **This is still a plain function, not a Chain of Responsibility class**,
  even though it now has an LLM fallback step like `date_ranges.py` does.
  The similarity to `date_ranges.py`'s chain is structural (fast path,
  then LLM), not a reason to force the same class machinery — five sites
  is still a small enough closed set that a `Handler` per step would be
  ceremony, not clarity.
- **Manually verified against the real DuckDB file**, not just the
  in-memory test doubles: resolving an unrecognized site persists it to
  `learned_site_aliases`; a *fresh* `LearnedSiteAliases` instance
  (standing in for a new process reading the same file) resolves the
  same mention with zero LLM calls; `--reset` regenerates mock data but
  leaves the learned table untouched.

## Sprint 5 — Agent layer: LangGraph pipeline

- **Category resolution's 4-handler chain is a real Chain of
  Responsibility**, unlike sites — the payoff `sites.match_known_site`'s
  docstring promised. Only the first two handlers (`ExactNameHandler`,
  `AliasHandler`) are `confidence="high"`; `SubstringHandler` is
  `"medium"`; the semantic handler's tier is computed from the raw
  similarity score against the two configured thresholds. This module
  never decides what to *do* with a non-`"high"` match — that's
  `agent.graph`'s call — so the resolution logic stays testable
  independent of the clarification-question wording built on top of it.
- **The category-resolution vector index is a second, separate Chroma
  collection** (`category_resolution_index`), never `category_notes` —
  `vectorstore.py`'s contract from Sprint 3, finally exercised. It's
  (re)indexed inline on every `build_adapters()` call rather than via an
  offline seed script like the notes corpus: the category list is small
  and must always match the DB exactly, so an `upsert`-based reindex on
  every startup is simpler than keeping a second script in sync.
- **`date_ranges.py` and `site_resolution.py` share a shape, not a base
  class**: both are "fast deterministic path, then an LLM asked only for
  what falls through." Neither is a shared abstraction — matching the
  project's running rule (see the site-resolution entry above) that a
  shared *shape* doesn't obligate a shared *class*.
- **`category_insights_unexpected_delta_threshold` (defined in Sprint 1,
  unused until now)**: `agent.metric_step`'s `MetricStep.fetch` checks every
  computed `PeriodComparison`'s `pct_delta` against it, in percentage
  points, and routes to `retrieve_notes` even when `wants_explanation`
  is `False` if any comparison crossed it — a big enough swing is worth
  explaining whether or not the user thought to ask "why."
- **The graph has exactly one branch point before any tool call**:
  `resolve_category`'s result. A missing mention, an unrecognized one, or
  a non-`"high"`-confidence match all route to `clarify` — the graph
  never guesses at a category, matching the "asks for clarification"
  behavior planned for category resolution back in the site-resolution
  entry above (in contrast to sites, which default, and dates, which ask
  the LLM).
- **A `"low"`-confidence category match is never named in the clarifying
  question.** Real end-to-end testing (below) found `"kicks"` landing as
  the semantic handler's *top* candidate at a low raw score — and the
  graph, as first written, still phrased that as "did you mean 'Board
  Games'?", which reads as far more confident than a low-similarity
  guess deserves. Fixed by branching on confidence tier in
  `resolve_category_node`: only `"medium"` gets a named "did you mean";
  `"low"` (and no match at all) gets an honest "I don't recognize that
  category." The resolution logic itself — `resolve_category`, the
  handlers, the confidence tiers — didn't change; only what the graph
  does with a `"low"` result did.
- **Manually verified end-to-end against a freshly-seeded, real DuckDB
  warehouse, the real `category_resolution_index`/`category_notes`
  Chroma collections, and this project's real `OPENAI_API_KEY`** — not
  simulated with `FakeChatModel`. `answer_question()` correctly handled
  a snapshot question, a date-range question, a month-over-month
  comparison (which correctly pulled in grounded notes on its own,
  having crossed `category_insights_unexpected_delta_threshold`), and a
  "why" question that correctly retrieved and cited the real
  taxonomy-migration notes. This same run is what caught the
  low-confidence clarification-wording issue above — real testing, not
  the test suite, found it, which is the whole reason to run it for real
  and not stop at `FakeChatModel` coverage.

## Sprint 6 — Streamlit UI, final README

- **`ui/app.py` never touches a raw DB/Chroma/LLM connection directly** —
  the chat itself goes through nothing but `agent.graph.answer_question`;
  the one other thing the page reads (the category-list sidebar, added
  post-sprint, see below) goes through `ListCategoriesCommand`, the same
  Command class `mcp_server.server` exposes. The hexagonal boundary
  promised since Sprint 0 holds all the way to the presentation layer —
  "no adapter imports," not "no imports below `agent`."
- **`st.cache_resource`, not `st.cache_data`, holds the `AdapterBundle`**
  across Streamlit reruns — it wraps live connections (a DuckDB handle, a
  Chroma client, an LLM client) that must survive a rerun as the same
  objects, not be serialized into a data cache and reconstructed.
- **Manually verified the app boots**: `uv run streamlit run
  src/category_insights/ui/app.py` served HTTP 200 with a clean server
  log against the real seeded warehouse and the real `OPENAI_API_KEY`. No
  browser automation tool was available in this environment to drive an
  actual chat turn through the rendered page — but the exact call the
  page makes, `answer_question()`, was already verified for real in
  Sprint 5's entry above.

## Post-sprint: conversation history, category sidebar, charts

- **Keep a pending category in the caller's session.** Streamlit stores the
  extracted intent, resolved site and candidate for the next turn. Confirming
  rechecks the ID and name against the live catalog and preserves dates, metrics
  and the original retrieval query. Declining clears the candidate and asks
  for a name or alias. A new question uses ordinary intent extraction.
  The shared compiled graph holds no pending conversation.
- **MCP remains stateless.** Send the original question and exact assistant
  prompt in history. The agent matches the prompt against current catalog names
  and extracts the original request again. Relative dates can be resolved anew
  on this path. Only the last six messages are forwarded by either client.
- **`AnswerResult` replaces a bare `str` as `answer_question`'s return
  type.** The text answer and a chart are two renderings of the *same*
  underlying data (a snapshot, a series, or a set of comparisons) —
  `AnswerResult` carries both so the UI never has to re-derive or
  re-fetch numbers it already has just to plot them. `MetricStep.fetch`
  populates exactly one of `metric_series`/`comparisons`/`snapshot`,
  mirroring its own three branches; `ui/app.py`'s `_build_chart` switches
  on the same three cases to pick `st.line_chart` vs `st.bar_chart`.
- **The category sidebar is a direct answer to "how would I know what to
  ask?"** — real testing kept surfacing mentions (`"kicks"`, `"Men's
  Running Shoes"` before the fixture fix, `"footwear"`) that either
  didn't exist or resolved with low confidence. Rather than only reacting
  after the fact with a clarifying question, the sidebar shows the real
  catalog upfront via `ListCategoriesCommand`.

## Post-sprint: change-point detection for "why" without a period

- **Median + median-absolute-deviation, not mean + standard deviation.**
  `find_change_points` ranks day-over-day deltas by a *robust* z-score
  specifically because it can return more than one candidate date. An
  ordinary mean/stdev z-score is itself dragged around by the outliers
  it's supposed to detect — adding a second, genuinely real but smaller
  event to a series can pull the mean and stdev up enough to make a
  *first* real event score lower than it did alone, or even push it
  below the threshold entirely. Median and MAD aren't pulled off-center
  by a handful of extreme points, so two distinct real events can both
  still score close to how significant they actually are.
- **The threshold (6.0) was measured, not picked.** An initial pass at
  3.0 — the textbook "looks statistically significant" bar — flagged 42
  of 76 real category/metric series in the seeded warehouse, when only 4
  have an actual injected event. The reason isn't a bug in the
  statistic: with dozens of series each contributing ~100 day-over-day
  deltas, the *maximum* of that many draws clears an ordinary 3-sigma
  bar most of the time by pure chance (a multiple-comparisons problem).
  Measuring the real seeded data directly — the 4 true events scored
  7.97-27.65, the highest pure-noise series scored 5.06 — gave a
  threshold with real margin on both sides, verified to flag exactly the
  4 real events and nothing else.
- **`ChangeStep.detect` only ever *adds* a branch, never replaces the
  existing snapshot fallback.** No candidates found (nothing stands out,
  or a period was already given, or the question wasn't a "why"
  question) falls through to `fetch_data` completely unchanged — a
  question this can't help with is exactly as well-answered as before
  the feature existed, never worse.
- **Manually verified against the real seeded warehouse and OpenAI key**:
  "why did image count change for Wireless Earbuds" (no period) found
  the real injected event's actual date and asked to confirm it; the
  same question shape for Laptop Chargers (no real event in that
  category) correctly fell through to a snapshot rather than a false
  positive.

## Post-sprint: two more "stuck loop" shapes

- **A single change-point candidate is acted on, never asked about.**
  The first version of `ChangeStep.detect` always asked "which date?,"
  even with exactly one candidate — and a reply that didn't add a new
  date (re-stating the category, say) produced the identical question
  again, since nothing about the underlying data had changed between
  calls. Fixed by writing a before/after window straight into `intent`
  via `QueryIntent.model_copy(update={...})` and letting the graph
  proceed to `fetch_data` normally — `ChangeStep.detect` only routes to
  `clarify` now when there's a *real* conflict (distinct metrics
  pointing at different dates), which is the one shape where asking
  actually resolves genuine ambiguity rather than restating an answer
  the data already gave.
- **A model limitation prompting alone couldn't fix.** Live testing
  found `gpt-4o-mini` keeping a wrong `category_mention` from earlier in
  a conversation instead of the value the latest message was actively
  correcting it with — reproduced consistently, and it survived
  strengthening `intent_extraction`'s prompt with an explicit "the
  latest message overrides anything said earlier" instruction. Rather
  than keep tuning the prompt against a model too small for reliable
  multi-turn correction reasoning, the fix moved to deterministic code:
  `_last_turn_asked_about_category()` checks whether the immediately
  preceding message was one of `resolve_category_node`'s own three
  clarification templates (shared as constants with the code that
  generates them, so they can't drift apart) and, only then, retries
  resolution against the raw latest message directly — bypassing
  extraction's judgment for just that one field, for just that one
  situation. A narrow, code-level fallback beats a wider prompt change
  when the failure is really "trust the model less here," not "phrase
  the instruction better."

### Switching analysis in the same chat

Streamlit keeps the resolved category, market and selected metric keys in
session state. It never shares the selection through the cached graph.
A standalone mode command creates a new query from that subject. Old dates,
comparison fields and explanation flags do not carry across modes.
A pending category confirmation takes precedence.

- **Trends** asks for a period. Choose dates or type “last 7 days”.
- **Compare** opens a new comparison. Bars show periods side by side.
- **Investigate** starts change detection and evidence retrieval. If no change
  point qualifies, the answer labels the fallback snapshot explicitly.
- **Overview** reads the latest snapshot for the selected metrics.

Text-only callers without a saved subject still need history for extraction.
Explicit mode requests override stale model dates before any date parsing.
See tests/test_guidance.py for the comparison → trends → investigation replay.
