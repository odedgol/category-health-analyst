# How to review a change to Category Insights

Read [the graph](../src/category_insights/agent/graph.py) first. Then follow the
row for the business rule you want to change. The two tables apply the same
ten questions to each component. They record design choices and open issues,
rather than assigning a score for the number of patterns used.

## Reading the code

1. **Single responsibility.** What one reason would make this component change?
2. **One level of abstraction.** Can a reader follow the policy without reading SQL or prompts?
3. **Story.** Can I describe the happy path and the reason for each branch?
4. **Dependency injection.** Which dependency can a test replace without opening a network connection?
5. **Naming.** Does the public name describe the business action or value?

| Component | 1. Owns | 2. Detail kept separate | 3. Path to follow | 4. Replaceable boundary | 5. Starting symbol |
|---|---|---|---|---|---|
| Graph | Execution order | Step constructors | Interpret → resolve → fetch → explain | Adapter bundle | build_graph, run_turn |
| Intent | Structured fields | Prompt text and dates | Extract → validate keys → resolve periods | ChatModel | extract_intent |
| Dates | Relative time | Provider classification | Known phrase → fallback → validate | Explicit clock, model | resolve_date_range |
| Categories | Best candidate | Chroma in rag/category_index.py | Exact → alias → substring → semantic | Ordered handlers and index | resolve_category |
| Sites | Marketplace ID | Cache and persistence | Registry → learned → classify → persist | SiteAliasStore | resolve_site_with_learning |
| Change detection | Rank daily jumps | Choice of time window | Magnitudes → scale → rank | Plain metric points | find_change_points |
| Query choice | Select query shape | SQL and numerical policy | Two periods → one → snapshot | Three commands | MetricStep.fetch |
| Data | Read/write warehouse | Comparison arithmetic in domain | Validate key → bind values → map rows | MetricsRepository | DuckDbRepository |
| MCP | Transport and schemas | Agent decisions | Validate → call → serialize | Adapter factory at startup | build_server |
| Retrieval | Find relevant notes | Index ingestion | Filter category → score → threshold | NoteRetriever | retrieve_category_notes |
| Presentation | Render result | Calculations | Compose lines → attach evidence → chart | Structured answer | format_answer, _build_chart |
| Startup | Resource lifetime | Agent policy | Connect → index → assemble | Settings and ports | build_adapters |
| Tests and load | Validate results | Driver separated from fixtures | Warm → schedule → validate → count | Scripted model, local DuckDB | experiment |

## Keeping the implementation small

6. **Command.** Which operation benefits from a reusable request contract?
7. **Chain of responsibility.** Who can decline and let the next handler try?
8. **Strategy.** Where do genuinely interchangeable implementations exist?
9. **Fail fast.** Which input or failure must stop this path?
10. **KISS.** Which abstraction can we omit? What risk remains?

| Component | 6. Command | 7. Chain | 8. Strategy | 9. Guard or gap | 10. Decision |
|---|---|---|---|---|---|
| Graph | Existing nodes | Conditional edges | Inject execution dependencies | Clarification exits before metric fetch | Reuse compiled topology per runtime, fresh state per turn |
| Intent | No extra wrapper | None | Structured chat provider | Unknown metric keys dropped. All unknown can widen to defaults | Separate prompt file, test wording and fields |
| Dates | Pure parser | Known then model | Date rules | Reject reversed model range | Keep the short branch list. Require bounded ranges before production |
| Categories | None | First match wins | Search index | Ask on medium or low confidence | Keep four handlers. No second routing framework |
| Sites | Store write | Three lookups | Alias store | Failed persistence must leave memory unchanged | Small registry. Unresolved explicit sites still default, a rollout risk |
| Changes | History command | None | Current MAD score, standard deviation fallback | No candidates for flat input | Test ranking independently from before/after windows |
| Query choice | History, comparison, snapshot | Exclusive cases | Same repository port | Missing metric preserves other comparisons | Three explicit branches |
| Data | Parameterized reads | None | DuckDB now, warehouse adapter proposed | Reject unknown SQL column names | Keep zero-baseline convention visible. Resolve before interpreting relative change |
| MCP | Six direct tools plus one graph entry | None | Caller chooses structured or natural language | Validate each schema. Add authorization to both paths before deployment | Reuse in-process commands |
| Retrieval | SearchCategoryNotesCommand | None | NoteRetriever implementations | Exclude other categories, drop low scores | Retrieve only for explanation or large delta |
| Presentation | No remote command | None | Text and chart views | Keep missing data distinct from zero | Same evidence for both views |
| Startup | None | None | Concrete adapter selection | Add readiness checks for stale index and unavailable stores | Local index upsert is suitable only for small catalogs |
| Tests and load | Scenario calls | None | Reuse vs rebuild | Invalid answer, rejection and exception counted separately | No live provider credentials or new load framework |

## Review exercises

- Follow “Why did camera image count change?” from intent to the candidate dates. Identify the two clarification exits. Change a confidence rule without touching SQL.
- Simulate a missing baseline. Check that successful comparisons survive and that the large-delta threshold is inclusive. A relative change of 10% is different from ten percentage points of coverage.
- Fail the alias write. Retry after recovery and confirm the failed value was never published in memory.
- Run the [capacity experiment](SYSTEM_DESIGN.md). Explain whether a latency improvement came from less work or from rejecting traffic.

## Residual design debt

The agent still imports the bundle from the composition root and commands from the MCP package.
If adding another runtime, move those shared contracts to the application boundary before
copying any transport code. A process-local alias cache can become stale across replicas.
The Streamlit session retains the message list even though only the last six messages
are passed to the model. Bound retention before serving multiple tenants.
