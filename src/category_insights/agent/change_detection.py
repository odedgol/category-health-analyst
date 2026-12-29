"""Rank daily changes by robust z-score. The workflow decides when to ask for dates."""

import statistics
from datetime import date
from itertools import pairwise

from category_insights.domain.models import MetricPoint

MIN_Z_SCORE = 6.0
"""How many (robust) standard deviations past the median delta counts as a real
change, not noise.

Calibrated against the real seeded mock warehouse (`scripts.seed_mock_data`,
120 days, the default `CATEGORY_INSIGHTS_MOCK_DATA_SEED`), not chosen
abstractly: across every category/metric series, the 4 real injected
events scored 7.97-27.65, and the single highest score among the ~70
series with *no* injected event (pure noise) was 5.06 — a textbook
3.0 "looks statistically significant" threshold is nowhere near
strict enough here, because with dozens of series each contributing many
day-over-day deltas, *something* clears 3 sigma by pure chance most of
the time (a multiple-comparisons problem, not a bug in the statistic
itself). 6.0 sits in the gap with real margin on both sides."""

MAX_CANDIDATES = 2
"""At most this many dates are ever offered in one clarifying question — more would
be a data dump, not a question someone can actually answer."""

_MAD_TO_STDEV = 1.4826
"""Scales MAD to be comparable to a standard deviation, for a normally-distributed
series — the standard constant for a robust z-score."""


def find_change_points(
    points: list[MetricPoint],
    max_candidates: int = MAX_CANDIDATES,
    min_z_score: float = MIN_Z_SCORE,
) -> list[date]:
    """Return up to `max_candidates` dates where the metric moved unusually much.

    Ranked by a robust z-score (median absolute deviation, not mean/
    stdev — see the module docstring for why) of the day-over-day delta
    magnitude, most significant first. `[]` when there's too little data
    (fewer than 3 points) or nothing clears the bar — an honest "nothing
    stands out," never a guess.
    """
    if len(points) < 3:
        return []

    changes = [(b.date, abs(b.value - a.value)) for a, b in pairwise(points)]
    scores = _rank_changes(changes)
    return [day for day, score in scores if score >= min_z_score][:max_candidates]


def _rank_changes(changes: list[tuple[date, float]]) -> list[tuple[date, float]]:
    magnitudes = [value for _, value in changes]
    median = statistics.median(magnitudes)
    mad = statistics.median(abs(value - median) for value in magnitudes)
    # A discrete series can have zero MAD while still containing a real jump.
    scale = _MAD_TO_STDEV * mad if mad else statistics.pstdev(magnitudes)
    if scale == 0:
        return []
    scores = [(day, (value - median) / scale) for day, value in changes]
    return sorted(scores, key=lambda item: item[1], reverse=True)
