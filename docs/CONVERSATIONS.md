# How the analyst follows a conversation

The Streamlit chat keeps a visible transcript, a current analysis and a pending
choice separately. A user can finish an analysis and still read its chart.
Starting over removes the model context, including the previous selection and
any unanswered confirmation. It does not erase visible messages.

## Try a complete conversation

| Message or control | Expected behavior |
|---|---|
| Hi | Show available operations, metrics and markets |
| Investigate | Request the missing category |
| Women's Running Shoes | Ask for the time window |
| Last week | Review the previous calendar week, including notes when available |
| What about Germany? | Keep the category, dates, metrics and investigation |
| What about Laptop Chargers? | Ask whether to keep the settings |
| Keep settings | Run the same analysis for the new category |
| Go back | Run the preceding selection again |
| Something else | Ask whether to stay on the same category |
| No | Request a new category without inheriting filters |
| Start over | Clear pending work and both stored selections |

Try **Last 7 days** for a rolling window including today. **Cancel** abandons a
draft and keeps the most recent completed selection. **Start fresh** in the
category switch selects the new category with default options. **Go back**
restores one set of inputs and queries current data, so the numbers may change.

## What makes a decision

```mermaid
flowchart TD
    A[Message or picker selection] --> B{Explicit command?}
    B -->|Reset or finish| C[Clear session context]
    B -->|Help| D[Keep current selection]
    B -->|Selection or known follow up| E[Apply dialogue policy]
    B -->|Free text| F[Extract action and query fields together]
    F --> E
    E --> G{Decision required?}
    G -->|Same category or keep settings| H[Wait for a choice]
    G -->|Ready to resolve| I[Resolve market and category in LangGraph]
    I --> J{Missing details?}
    J -->|Yes| K[Save draft and ask for missing input]
    J -->|No| L[Read metrics and applicable notes]
    L --> M[Save selection and previous inputs]
    H --> A
    K --> A
```

- [ConversationManager](../src/category_insights/agent/conversation.py) handles
  one event. Buttons and known phrases use local rules. For other messages the
  existing structured extraction returns the action and fields in one call.
  Date or site fallback may still require a provider call.
- [Session and rules](../src/category_insights/agent/dialogue.py) keep two
  selections, a pending decision and bounded clarification history. A new
  question uses its own filters. A follow-up may inherit missing fields for
  the same subject. A mode change drops stale comparison windows.
- [Query planner](../src/category_insights/agent/query_planner.py) checks for
  missing periods before analytics. A guided investigation asks for dates.
  A direct undated explanation can still use the graph's change detection.
- [Streamlit](../src/category_insights/ui/app.py) owns state per browser session.
  The compiled graph is shared. The separate MCP tool remains caller-managed
  with its existing history contract. Its clients must clear their own history.
  There is no new database or cross-device persistence.

## Validation and production limits

Run from the repository root with the locked environment.

```bash
uv run --frozen pytest -q tests/test_dialogue.py tests/test_guidance.py tests/test_confirmation.py
uv run --frozen python -m benchmarks.conversations
```

The benchmark warms four independent graph and DuckDB workers, then checks
ten conversations per worker. Each conversation has ten turns, including a
market switch, restoration and reset. A wrong stage, unexpected series length
or leaked final state fails the run. The p95 measures complete conversations,
excluding startup and user think time. It does not measure HTTP, shared DuckDB
contention or a live LLM. The two-session regression test also interleaves
two callers on one graph.

For multiple replicas, store the session behind an authenticated tenant and
conversation ID, expire old sessions and use versioned updates for concurrent
tabs. Keep a separate transcript retention policy. Measure re-asks, wrong
filter carryover, fallback calls and time per completed analysis. Evaluate
real model paraphrases and provider failures before rollout.
