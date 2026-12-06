"""Anti-leak helpers. Wraps seed stats_leakage + as_of join rules."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from seed.audit.stats_leakage import (
    LEAK_TAG,
    TimestampedRow,
    assert_chrono_split_bounds,
    assert_label_causality,
    assert_mint_disjoint,
    assert_temporal_suite,
)

__all__ = [
    "LEAK_TAG",
    "TimestampedRow",
    "TemporalLeakError",
    "assert_chrono_split_bounds",
    "assert_label_causality",
    "assert_mint_disjoint",
    "assert_temporal_suite",
    "as_of_join",
    "assert_feature_before_decision",
]


class TemporalLeakError(ValueError):
    """Future information used as an input feature."""


def assert_feature_before_decision(
    feature_available_ts: float | None,
    decision_ts: float,
    *,
    field: str = "feature",
) -> None:
    if feature_available_ts is None:
        raise TemporalLeakError(f"{field}: availability unknown — refuse silent join")
    if float(feature_available_ts) > float(decision_ts):
        raise TemporalLeakError(
            f"{field}: available_ts {feature_available_ts} > decision_ts {decision_ts}"
        )


def as_of_join(
    decision_ts: float,
    candidates: Sequence[Mapping[str, Any]],
    *,
    ts_key: str = "available_ts",
    value_key: str = "value",
) -> Any | None:
    """Return latest candidate with available_ts <= decision_ts. Never future."""
    best = None
    best_ts = None
    for row in candidates:
        ts = row.get(ts_key)
        if ts is None:
            continue
        try:
            tsf = float(ts)
        except (TypeError, ValueError):
            continue
        if tsf > float(decision_ts):
            continue
        if best_ts is None or tsf >= best_ts:
            best_ts = tsf
            best = row.get(value_key, row)
    return best
