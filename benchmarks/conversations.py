"""Run independent conversations in parallel, excluding runtime startup."""

import json
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from threading import Barrier
from time import perf_counter

from langsmith import tracing_context

from benchmarks.workload import TODAY, offline_runtime
from category_insights.agent.conversation import ConversationManager
from category_insights.agent.dialogue import Session, Stage
from category_insights.agent.graph import build_graph

SCRIPT = (
    ("hi", Stage.IDLE),
    ("Cameras", Stage.OPTIONS),
    ("Investigate", Stage.OPTIONS),
    ("last 7 days", Stage.RESULTS),
    ("What about Germany?", Stage.RESULTS),
    ("Go back", Stage.RESULTS),
    ("Trends", Stage.OPTIONS),
    ("Help", Stage.OPTIONS),
    ("last 7 days", Stage.RESULTS),
    ("Start over", Stage.IDLE),
)


def replay(manager):
    state = Session()
    for message, stage in SCRIPT:
        state, result = manager.turn(state, message)
        if state.stage != stage:
            raise RuntimeError(f"Unexpected state after {message}")
        if message == "last 7 days" and len(result.metric_series.get("image_count", [])) != 7:
            raise RuntimeError("Lost US data or date range")
        if message == "What about Germany?" and state.active.site_mention != "Germany":
            raise RuntimeError("Wrong market")
    if state != Session():
        raise RuntimeError("Reset leaked context")


def worker(ready, count):
    try:
        with tracing_context(enabled=False), offline_runtime(0) as (adapters, handlers, settings):
            manager = ConversationManager(
                build_graph(adapters, handlers, settings),
                adapters.chat_model,
                adapters.repository.list_categories(),
                TODAY,
            )
            replay(manager)
            ready.wait(timeout=60)
            samples = []
            for _ in range(count):
                start = perf_counter()
                replay(manager)
                samples.append((perf_counter() - start) * 1000)
            return samples
    except Exception:
        ready.abort()
        raise


def main(workers=4, per_worker=10):
    ready = Barrier(workers)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        runs = [pool.submit(worker, ready, per_worker) for _ in range(workers)]
        times = sorted(t for run in runs for t in run.result())
    print(
        json.dumps(
            {
                "workers": workers,
                "sessions": len(times),
                "turns": len(times) * len(SCRIPT),
                "conversation_p95_ms": round(times[ceil(0.95 * len(times)) - 1], 2),
            }
        )
    )


if __name__ == "__main__":
    main()
