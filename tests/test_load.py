from argparse import Namespace

import pytest

from benchmarks.load import Sample, experiment, summarize
from benchmarks.workload import CASES


def test_rejections_and_wrong_answers_are_not_successes():
    report = summarize([Sample("history", 5, None), Sample("snapshot", 90, "wrong_answer")], 1, 2)
    assert report["offered"] == 3
    assert report["rejected"] == 1
    assert report["passed"] == 1
    assert report["errors"] == {"wrong_answer": 1}
    assert report["validated_per_second"] == 0.5
    assert report["latency_ms"] == {"p50": 5, "p95": 90, "p99": 90}


@pytest.mark.parametrize("mode", ["reuse", "rebuild"])
def test_offline_load_smoke(mode):
    report = experiment(
        Namespace(mode=mode, workers=2, queue=10, requests=10, rate=100, delay_ms=0)
    )
    assert report["passed"] == 10
    assert report["completed_by_case"] == dict.fromkeys(CASES, 2)
