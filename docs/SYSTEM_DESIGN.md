# Category Insights | System design interview

## 1. Start with one decision

A product manager asks, “Why did the number of images for cameras drop in Germany?”
The system has to identify the market, choose a period, compute the change and decide
whether there is evidence for a possible explanation. A numeric difference alone
cannot establish a cause. The same query arrives through chat or an MCP client.

**My design goal.** Let analysts ask questions in natural language while keeping
metric definitions, arithmetic and data access inspectable. Spend model calls on
interpretation. Preserve the evidence used for the answer.

This document describes the independent repository and a proposed company deployment.
The deployment diagram and sizing assumptions are a design exercise. They do not
describe any employer's internal architecture.

## 2. Agree on the contract before drawing the architecture

| Question | Decision |
|---|---|
| Who? | Product managers, monitoring teams, analysts and trusted service clients |
| Which inputs? | Question and up to six recent messages, or a structured tool request with IDs, metric and dates |
| What comes back? | Answer plus a snapshot, series or comparison, or a request for clarification |
| Which rules? | Only registered metrics, category-scoped notes, deterministic calculations, no guessing ambiguous categories |
| Which failures matter? | Incorrect market, missing period, stale data, invalid permissions, unavailable provider or excessive latency |
| Outside scope | Editing catalog data, declaring a definitive root cause, autonomous remediation |

**Proposed targets to confirm with the interviewer.** For interactive requests aim
for p95 below 3 seconds, 99.9% monthly availability and a visible data timestamp.
Set separate targets for structured reads, clarification and model-assisted questions.
Count overload and deadline failures in availability. Review wrong answers separately
using labeled cases. The offline load test establishes none of these service guarantees.

## 3. What runs today

```mermaid
flowchart TD
  U[Streamlit chat] --> G[Compiled LangGraph]
  C[MCP client] --> S[MCP server]
  S -->|ask_category_insights| G
  S -->|Six structured tools| T[In-process commands]
  G --> I[Extract typed intent using the model]
  I --> R[Resolve dates, site and category]
  R -->|Uncertain category| Q[Ask for clarification]
  R -->|Resolved| W[Find a relevant change if needed]
  W -->|Ambiguous dates| Q
  W -->|Ready| T
  T --> D[(DuckDB metrics)]
  T -->|Explanation or large delta| N[(Chroma analyst notes)]
  D --> F[Format values and available evidence]
  N --> F
```

The UI and MCP each build their own runtime. The compiled graph can serve successive
turns with fresh inputs. There is no global conversation state in the graph.
The one-shot Python function still compiles on demand. Each natural-language turn
starts with structured model extraction. Known dates and site names resolve locally.
Exact, alias and substring matches precede semantic search. A direct structured
tool call skips intent extraction. It can still require embeddings for notes.

For an undated explanation request, inspect a 150-day lookback. Score daily jumps
using median absolute deviation and a standard-deviation fallback. One distinct
candidate date yields two seven-day windows. Multiple dates trigger clarification.
With no candidate the current implementation can fall back to a snapshot.
A production response should explicitly say when it cannot locate the change.

Comparisons use the earlier period as baseline. A change from 80 to 88 is a 10%
relative increase. If the metric is a percentage, that is an eight percentage point
increase. The current retrieval threshold uses absolute relative change multiplied
by 100. The zero-baseline convention returns zero relative change. I would make
that case explicitly undefined before a company rollout.

## 4. Proposed production architecture

```mermaid
flowchart TD
  A[Web and MCP clients] --> B[Gateway and identity verification]
  B --> C[Authorize scope and enforce quotas]
  C --> D{Request shape}
  D -->|Interactive| E[Stateless Python replicas]
  D -->|Long report| J[Bounded durable job queue]
  J --> K[Report workers]
  E --> F[Shared application services]
  K --> F
  F --> L[Model gateway with a concurrency budget]
  F --> M[Authorized metric commands]
  F --> N[Scoped retrieval]
  M --> H[(ClickHouse API)]
  N --> V[(Versioned vector index)]
  F --> P[(Reviewed aliases and audit metadata)]
  F -.-> O[Metrics, traces and redacted logs]
```

**Request path.** Authenticate the actor. Derive organization and market grants
from trusted identity. Validate site, category, metrics and maximum date range at
the command boundary for both entry points. Filter before retrieval, aggregation
and caching. A model suggestion cannot expand the caller's scope. Recheck
permissions on delayed jobs. Return evidence timestamps and metric definitions.

**Deployment.** Start with one application service and horizontal replicas behind
a load balancer. Give each replica a compiled graph and bounded pools. Keep the
interactive path synchronous. Separate long reports only when measured duration
or cost justifies queueing. Give jobs idempotency keys, deadlines and a terminal
failure state. Store results behind the same authorization checks as submission.
Keep chat history caller-scoped and limit retention.

**Data.** Implement the existing repository port against an approved read-only
ClickHouse API. Batch metrics for a category, bound scan ranges and push aggregation
down. Keep DuckDB for local replay and contract tests. The current shared connection
and process-local alias dictionary need concurrency testing before multi-user use.
Do not share a mutable DuckDB cursor between parallel requests. Refresh the search
index offline and switch versions after validation. Persist reviewed aliases in a
shared store with tenant scope and invalidation. A learned mapping is data, never
an authorization grant.

## 5. Sizing and trade-offs

Assume 20 interactive requests/s, a mean of 1.2 model calls per request, and
0.8 seconds mean provider time. Little's law gives about 19.2 concurrent model
calls. At 75% planned utilization that suggests 26 slots across replicas, subject to
token and request quotas. If the provider permits only 12 concurrent calls, the
approximate ceiling is 12 / (0.8 × 1.2) = 12.5 requests/s before other bottlenecks.
More API replicas alone cannot fix this. These are hypothetical inputs.

| Choice | Benefit | Cost and trigger to reconsider |
|---|---|---|
| Compile once per runtime | Avoid repeated graph assembly | Rebuild on configuration change. Never cache conversation state in a node |
| Commands for structured inputs | Skip model extraction | Clients must provide IDs and dates. Require the same policy checks |
| DuckDB vs remote analytics | Local testing is cheap and reproducible | Remote data adds latency and freshness concerns. Run parity tests for nulls and dates |
| Conditional retrieval | Avoid unnecessary searches | Can miss context. Track evidence recall and compare thresholds offline |
| Bounded queues | Limit tail latency and memory | Reject excess requests. Return a retry hint and count every rejection |
| Scoped result cache | Lower repeated warehouse load | Include grants, metric version, range and watermark in the key. Invalidate on policy changes |
| Synchronous vs queued work | Immediate feedback for short questions | Queueing gives durability but adds polling, cancellation and duplicate handling |

## 6. Walk through failure and rollout

| Event | Proposed response | Signal |
|---|---|---|
| Unknown explicit site | Ask instead of silently using the current US default | Default and clarification rates |
| All extracted metric names invalid | Ask for a supported metric before an empty selection can expand to all | Rejected keys |
| Model timeout or throttling | Enforce a request deadline. Retry only transient reads within budget. Offer structured queries | Model wait, tokens, retries, 429s |
| Warehouse missing data | Preserve successful metrics and identify the missing period. Never invent zeroes | Partial responses, scan time, watermark |
| Search unavailable | Mark explanation unavailable and return verified numbers where possible | Retrieval failures and evidence coverage |
| Saturation | Per-tenant limits, bounded wait, reject before expensive work | Queue depth, rejections, p95 and p99 including wait |
| Bad release | Canary and replay a labeled suite. Roll back graph, prompt and index versions together | Wrong market, metric, date or unsupported explanation |

Trace each request across route, model, warehouse and retrieval spans with a correlation
ID. Keep raw prompts and identifiers out of metric labels. Evaluate correctness
against a golden set before considering model cost improvements.

**Launch sequence.** Close authorization and ambiguity gaps first. Replay known
queries against both repositories. Test concurrent sessions and failure handling.
Run a staging workload through the real transport with provider limits and
representative data. Canary read-only traffic, then expand only if latency,
accuracy and isolation checks hold. This repository currently supplies a
[local experiment](../benchmarks/README.md) and a [code review](ENGINEERING_REVIEW.md).

## 7. Interview close

I would show the latency and rejection numbers together. Then I would ask which
resource saturated first. The load test tells me how the local graph behaved
under a specified arrival rate. Provider wait, database time, queue wait and CPU
traces in staging would tell me what to scale next.
