# What limits Category Insights throughput?

Start with the [service design](../docs/SYSTEM_DESIGN.md). This experiment isolates
two decisions. How much work do we save by compiling a graph once per worker?
What happens to latency and rejected work when we double concurrency?

## Reproduce from the repository root

```bash
uv sync --frozen
uv run --frozen python -m benchmarks.load --workers 4 --rate 40 --requests 200 --delay-ms 40 --queue 8 --max-p95-ms 500
uv run --frozen python -m benchmarks.matrix > local-results.jsonl
```

The first command after sync is a smoke gate. Any wrong answer, exception,
rejection or p95 above the example 500 ms budget fails the command.
The matrix records all profiles before exiting. Any error or rejection at
40 requests/s fails the matrix. At 120 requests/s rejections are expected
and only errors or incorrect answers fail the profile. The recorded matrix
**failed its baseline gate** because the rebuild control dropped requests.
The reuse profile passed at 40 requests/s in all three trials.

## Measured locally

Linux, Python 3.12.16, locked dependencies. Each row combines three five-second
runs, reversing profile order between runs. Counts are sums. Rates and latency
percentiles are medians of the three run-level statistics.
[Inspect the twelve raw observations](results.jsonl).

| Graph | Workers | Offered/s | Correct / offered | Rejected | Validated/s | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Rebuild | 4 | 40 | 551 / 600 | 49 | 33.52 | 135.44 | 483.11 | 523.30 |
| Reuse | 4 | 40 | 600 / 600 | 0 | 39.72 | 53.63 | 67.90 | 115.55 |
| Reuse | 4 | 120 | 1029 / 1800 | 771 | 66.26 | 168.05 | 226.16 | 260.67 |
| Reuse | 8 | 120 | 1340 / 1800 | 460 | 84.08 | 164.89 | 261.21 | 297.63 |

All admitted requests passed their case checks. Baseline p95 varied from 235
to 725 ms for rebuild and 65 to 93 ms for reuse. Reuse is the better default
here. At 120/s, doubling workers reduced rejections from 42.8% to 25.6%
while p95 increased. Neither configuration sustained the offered rate.
The experiment does not isolate the reason for saturation.

## What the numbers mean

- An open-loop driver schedules arrivals independently of previous completions.
  It rotates snapshot, history, comparison, explanation and clarification.
  Each worker warms up on every case before timing begins.
- Each thread owns an in-memory DuckDB database with one category and 14 days,
  a real repository and graph, scripted intent with a 40 ms delay and fixture notes.
  The rebuild control uses the one-shot helper for each question.
- The driver's eight waiting slots bound the experiment. A full queue increments
  the rejection counter. Production admission control is still a design proposal.
- Latency starts at the scheduled arrival, including driver delay and queue wait,
  and ends after validation. Nearest-rank percentiles exclude rejections.
  Validated throughput includes draining workers and uses at least the offered duration.
- No live model, Chroma, ClickHouse, shared database connection, UI or MCP transport
  is measured. A short run cannot set a production SLO or prove session isolation.

## Next production experiment

Replay a sanitized, representative mix through staging with real authentication,
tenant isolation and provider quotas. Run a ramp, a sustained plateau and recovery
after a burst. Reconcile arrivals with successes, errors, timeouts and rejections.
Check answer quality by query type and verify isolation across concurrent users.
Track CPU, memory, provider wait, database time and queue depth before changing
the worker count. Rehearse provider throttling and a stalled warehouse.
