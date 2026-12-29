"""Apply the same comparison policy to averages from any analytics store."""

from category_insights.domain.models import DateRange, PeriodComparison
from category_insights.metrics import TrendDirection, get_metric


def compare_averages(
    category_id: int,
    site_id: int,
    metric_key: str,
    period_a: DateRange,
    period_b: DateRange,
    value_a: float,
    value_b: float,
) -> PeriodComparison:
    """Preserve the existing zero-baseline convention for downstream consumers."""
    absolute_delta = value_b - value_a
    pct_delta = 0.0 if value_a == 0 else absolute_delta / value_a

    trend_direction = get_metric(metric_key).trend_direction
    improved = (
        value_b > value_a
        if trend_direction == TrendDirection.HIGHER_IS_BETTER
        else value_b < value_a
    )

    return PeriodComparison(
        category_id=category_id,
        site_id=site_id,
        metric_key=metric_key,
        period_a=period_a,
        period_b=period_b,
        value_a=value_a,
        value_b=value_b,
        absolute_delta=absolute_delta,
        pct_delta=pct_delta,
        improved=improved,
    )
