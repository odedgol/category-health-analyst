"""Repeat paired graph and capacity experiments. Print one JSON record per run."""

import json
from dataclasses import asdict, dataclass

from benchmarks.load import experiment


@dataclass(frozen=True)
class Profile:
    mode: str
    workers: int
    rate: int
    delay_ms: int = 40
    queue: int = 8

    @property
    def requests(self) -> int:
        return 5 * self.rate


def main():
    profiles = [
        Profile("rebuild", 4, 40),
        Profile("reuse", 4, 40),
        Profile("reuse", 4, 120),
        Profile("reuse", 8, 120),
    ]
    failed = False
    for trial in range(1, 4):
        for profile in profiles:
            report = experiment(profile)
            print(json.dumps({"trial": trial, **asdict(profile), **report}), flush=True)
            if report["errors"] or (profile.rate == 40 and report["rejected"]):
                failed = True
        profiles.reverse()
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
