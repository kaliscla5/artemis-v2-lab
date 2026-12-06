"""V24-T6 — statistical validation harness (compliance helpers, no train)."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from seed.audit.stats_leakage import (
    LEAK_TAG,
    TimestampedRow,
    assert_label_causality,
    assert_mint_disjoint,
)


class ValidationError(Exception):
    pass


@dataclass
class SplitSpec:
    train_end_ts: float
    val_end_ts: float
    embargo_hours: float | None
    y_windows_used: bool = True


@dataclass
class RowRef:
    mint: str
    ts: float
    payload: dict[str, Any]


def leak_status(embargo_hours: float | None) -> str:
    if embargo_hours is None:
        return LEAK_TAG
    if embargo_hours < 0:
        raise ValidationError("embargo_hours must be >= 0")
    return "EMBARGO_SET"


def assert_claim_allowed(*, embargo_hours: float | None, holdout_independent: bool) -> None:
    if leak_status(embargo_hours) == LEAK_TAG:
        raise ValidationError("claim forbidden: embargo_hours is null (LEAK_UNCHECKED)")
    if not holdout_independent:
        raise ValidationError("claim forbidden: holdout not independent of Y1–Y81")


def chronological_groups(
    rows: Sequence[Mapping[str, Any]],
    *,
    ts_key: str = "ts",
    mint_key: str = "mint",
) -> list[RowRef]:
    out: list[RowRef] = []
    for row in rows:
        ts = row.get(ts_key) or row.get("closed_at") or row.get("opened_at")
        mint = str(row.get(mint_key) or "")
        if ts is None or not mint:
            continue
        out.append(RowRef(mint=mint, ts=float(ts), payload=dict(row)))
    out.sort(key=lambda r: r.ts)
    return out


def _purge_overlapping_mints(
    left: list[RowRef],
    right: list[RowRef],
) -> tuple[list[RowRef], list[RowRef]]:
    """Assign each mint to the split where it first appears (by min ts)."""
    first: dict[str, float] = {}
    for r in left + right:
        prev = first.get(r.mint)
        if prev is None or r.ts < prev:
            first[r.mint] = r.ts
    left_mints = {r.mint for r in left}
    right_mints = {r.mint for r in right}
    shared = left_mints & right_mints
    for mint in shared:
        # keep mint only in the earlier-boundary side (left)
        right = [r for r in right if r.mint != mint]
    return left, right


def temporal_mint_split(
    rows: Sequence[RowRef],
    spec: SplitSpec,
) -> dict[str, list[RowRef]]:
    embargo_s = (spec.embargo_hours or 0.0) * 3600.0
    train: list[RowRef] = []
    val: list[RowRef] = []
    test: list[RowRef] = []
    for row in rows:
        if row.ts <= spec.train_end_ts:
            train.append(row)
        elif row.ts <= spec.val_end_ts:
            if spec.embargo_hours and row.ts < spec.train_end_ts + embargo_s:
                continue
            val.append(row)
        else:
            if spec.embargo_hours and row.ts < spec.val_end_ts + embargo_s:
                continue
            test.append(row)
    train, val = _purge_overlapping_mints(train, val)
    train, test = _purge_overlapping_mints(train, test)
    val, test = _purge_overlapping_mints(val, test)
    assert_mint_disjoint(
        [r.mint for r in train],
        [r.mint for r in val],
        [r.mint for r in test],
    )
    return {"train": train, "val": val, "test": test}


def walk_forward_windows(
    t_min: float,
    t_max: float,
    *,
    n_folds: int = 3,
    embargo_hours: float | None = None,
) -> list[SplitSpec]:
    if n_folds < 2:
        raise ValidationError("n_folds >= 2")
    span = t_max - t_min
    if span <= 0:
        raise ValidationError("empty time span")
    specs: list[SplitSpec] = []
    for i in range(1, n_folds + 1):
        train_end = t_min + span * (i / (n_folds + 1))
        val_end = t_min + span * ((i + 0.5) / (n_folds + 1))
        specs.append(
            SplitSpec(
                train_end_ts=train_end,
                val_end_ts=val_end,
                embargo_hours=embargo_hours,
                y_windows_used=True,
            )
        )
    return specs


def cluster_bootstrap_mean(
    values_by_mint: Mapping[str, Sequence[float]],
    *,
    n_boot: int = 200,
    seed: int = 0,
) -> dict[str, float | None]:
    """Bootstrap over mints (not rows) — respects midhold dependence."""
    mints = [m for m, vals in values_by_mint.items() if vals]
    if not mints:
        return {"mean": None, "p05": None, "p95": None, "n_mints": 0.0}
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_boot):
        sample = [rng.choice(mints) for _ in mints]
        acc: list[float] = []
        for m in sample:
            acc.extend(values_by_mint[m])
        means.append(sum(acc) / len(acc))
    means.sort()

    def q(p: float) -> float:
        return means[max(0, min(len(means) - 1, int(p * (len(means) - 1))))]

    return {
        "mean": sum(means) / len(means),
        "p05": q(0.05),
        "p95": q(0.95),
        "n_mints": float(len(mints)),
    }


def compare_abcd(
    metric_a: float,
    metric_b: float,
    metric_c: float,
    metric_d: float,
) -> dict[str, Any]:
    beats = {
        "beats_A": metric_d > metric_a,
        "beats_B": metric_d > metric_b,
        "beats_C": metric_d > metric_c,
    }
    return {
        **beats,
        "all_three": all(beats.values()),
        "metrics": {"A": metric_a, "B": metric_b, "C": metric_c, "D": metric_d},
        "edge_claim": False,
    }


def holm_correction(p_values: Sequence[float], alpha: float = 0.05) -> list[bool]:
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    m = len(p_values)
    reject = [False] * m
    for rank, (idx, p) in enumerate(indexed):
        thr = alpha / (m - rank)
        if p <= thr:
            reject[idx] = True
        else:
            break
    return reject


def assert_feature_label_order(feature_ts: float, label_ts: float, mint: str = "x") -> None:
    assert_label_causality(
        TimestampedRow(mint=mint, detect_ts=feature_ts, feature_ts=feature_ts, label_ts=label_ts)
    )
