"""Open-loop graph load test. See docs/SYSTEM_DESIGN.md for the measurement boundary."""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from math import ceil, isfinite
from queue import Full, Queue
from threading import Barrier
from time import perf_counter, sleep

from langsmith import tracing_context

from benchmarks.workload import CASES, workload


@dataclass(frozen=True)
class Sample:
    case: str
    elapsed_ms: float
    error: str | None


def measure(run, case, scheduled):
    try:
        error = None if run(case) else "wrong_answer"
    except Exception as exc:
        error = type(exc).__name__
    return Sample(case, (perf_counter() - scheduled) * 1000, error)


def worker(jobs, ready, mode, delay_ms):
    samples = []
    try:
        with tracing_context(enabled=False), workload(mode, delay_ms) as run:
            for case in CASES:
                if not run(case):
                    raise RuntimeError(f"Warmup failed for {case}")
            ready.wait(timeout=90)
            while (job := jobs.get()) is not None:
                samples.append(measure(run, *job))
    except Exception:
        ready.abort()
        raise
    return samples


def drive(jobs, requests, rate):
    start = perf_counter()
    rejected = 0
    for index in range(requests):
        scheduled = start + index / rate
        wait = scheduled - perf_counter()
        if wait > 0:
            sleep(wait)
        try:
            jobs.put_nowait((CASES[index % len(CASES)], scheduled))
        except Full:
            rejected += 1
    return start, rejected


def summarize(samples, rejected, seconds):
    latencies = sorted(s.elapsed_ms for s in samples)
    errors = Counter(s.error for s in samples if s.error)
    passed = len(samples) - sum(errors.values())
    return {
        "offered": len(samples) + rejected,
        "rejected": rejected,
        "errors": dict(errors),
        "passed": passed,
        "validated_per_second": round(passed / seconds, 2),
        "completed_by_case": dict(Counter(s.case for s in samples)),
        "latency_ms": {
            f"p{p}": round(latencies[ceil(len(latencies) * p / 100) - 1], 2) for p in (50, 95, 99)
        }
        if latencies
        else {},
    }


def experiment(args):
    jobs = Queue(maxsize=args.queue)
    ready = Barrier(args.workers + 1)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        workers = [
            pool.submit(worker, jobs, ready, args.mode, args.delay_ms) for _ in range(args.workers)
        ]
        try:
            ready.wait(timeout=90)
            start, rejected = drive(jobs, args.requests, args.rate)
        finally:
            for _ in workers:
                jobs.put(None, timeout=90)
        samples = [sample for future in workers for sample in future.result()]
    elapsed = max(perf_counter() - start, args.requests / args.rate)
    return summarize(samples, rejected, elapsed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["reuse", "rebuild"], default="reuse")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--queue", type=int, default=8)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--rate", type=int, default=40)
    parser.add_argument("--delay-ms", type=float, default=40)
    parser.add_argument("--max-p95-ms", type=float)
    args = parser.parse_args()
    if not 1 <= args.workers <= 32 or min(args.requests, args.rate, args.queue) < 1:
        parser.error("Use 1–32 workers and positive request, rate and queue values")
    if not 0 <= args.delay_ms <= 5000:
        parser.error("Delay must be between 0 and 5000 ms")
    if args.max_p95_ms is not None and (not isfinite(args.max_p95_ms) or args.max_p95_ms <= 0):
        parser.error("A p95 budget must be positive and finite")
    report = experiment(args)
    print(json.dumps({"config": vars(args), **report}))
    if report["passed"] != args.requests:
        return 1
    if args.max_p95_ms and report["latency_ms"]["p95"] > args.max_p95_ms:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
