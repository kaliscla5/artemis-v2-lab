"""P4 / AUDIT-7 — Fuites temporelles, embargo, bootstrap par blocs.

Seed copy of bot-pc/audit/stats_leakage.py (executed-bytes lineage via PIN).
Lab imports this copy — never imports live bot-pc.audit at runtime.
"""

from __future__ import annotations

import random
import statistics
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

LEAK_TAG = "LEAK_UNCHECKED"

# TODO humain — laisser None tant qu'APPROVALS n'a pas fixé H ; ne pas inventer.
DEFAULT_EMBARGO_HOURS: float | None = None


@dataclass(frozen=True)
class TimestampedRow:
    mint: str
    detect_ts: float
    feature_ts: float | None = None
    label_ts: float | None = None
    score_ts: float | None = None


class EmbargoPolicyError(ValueError):
    """Config embargo ambiguë quand un contrôle est exigé."""


def require_embargo_hours(
    embargo_hours: float | None,
    *,
    context: str,
    required: bool = True,
) -> float:
    """Refuse embargo null ou invalide lorsqu'un contrôle forward/stats l'exige."""
    if not required:
        if embargo_hours is None:
            return 0.0
        if embargo_hours < 0:
            raise EmbargoPolicyError(f"embargo_hours négatif interdit ({context})")
        return float(embargo_hours)
    if embargo_hours is None:
        raise EmbargoPolicyError(
            f"embargo_hours null interdit pour {context} — décision humaine requise"
        )
    if embargo_hours <= 0:
        raise EmbargoPolicyError(
            f"embargo_hours doit être > 0 pour {context} (reçu {embargo_hours})"
        )
    return float(embargo_hours)


def assert_chrono_split_bounds(
    train_max: float,
    val_min: float,
    val_max: float,
    test_min: float,
) -> None:
    if train_max > val_min:
        raise AssertionError("temporal leakage: train overlaps val")
    if val_max > test_min:
        raise AssertionError("temporal leakage: val overlaps test")


def assert_mint_disjoint(
    train: Sequence[str],
    val: Sequence[str],
    test: Sequence[str],
) -> None:
    tr, va, te = set(train), set(val), set(test)
    if tr & va:
        raise AssertionError("mint leakage: train∩val")
    if va & te:
        raise AssertionError("mint leakage: val∩test")
    if tr & te:
        raise AssertionError("mint leakage: train∩test")


def assert_label_causality(row: TimestampedRow) -> None:
    if row.feature_ts is not None and row.label_ts is not None:
        if row.feature_ts > row.label_ts:
            raise AssertionError("feature_ts after label_ts")
    if row.score_ts is not None and row.label_ts is not None:
        if row.score_ts > row.label_ts:
            raise AssertionError("score_ts after label_ts")
    if row.score_ts is not None and row.feature_ts is not None:
        if row.score_ts < row.feature_ts:
            raise AssertionError("score_ts before feature_ts (inversion)")


def assert_embargo(
    rows: Iterable[TimestampedRow],
    t0: float,
    embargo_hours: float | None,
    *,
    required: bool = False,
) -> str:
    """Vérifie features/scores après t0+H. Retourne tag métrique."""
    if embargo_hours is None:
        if required:
            raise EmbargoPolicyError("embargo requis mais hours=null")
        return LEAK_TAG
    if embargo_hours < 0:
        raise EmbargoPolicyError("embargo_hours négatif")
    horizon = embargo_hours * 3600.0
    cutoff = t0 + horizon
    for r in rows:
        if r.feature_ts is not None and r.feature_ts > cutoff:
            raise AssertionError("embargo violated on feature_ts")
        if r.score_ts is not None and r.score_ts > cutoff:
            raise AssertionError("embargo violated on score_ts")
        if r.label_ts is not None and r.label_ts < t0:
            raise AssertionError("label_ts before t0 (fuite passé)")
    return "OK"


def assert_temporal_suite(
    *,
    train_max: float,
    val_min: float,
    val_max: float,
    test_min: float,
    train_mints: Sequence[str],
    val_mints: Sequence[str],
    test_mints: Sequence[str],
    rows: Iterable[TimestampedRow] | None = None,
    t0: float | None = None,
    embargo_hours: float | None = DEFAULT_EMBARGO_HOURS,
    embargo_required: bool = False,
) -> Mapping[str, Any]:
    assert_chrono_split_bounds(train_max, val_min, val_max, test_min)
    assert_mint_disjoint(train_mints, val_mints, test_mints)
    tag = LEAK_TAG
    if rows is not None and t0 is not None:
        for r in rows:
            assert_label_causality(r)
        tag = assert_embargo(rows, t0, embargo_hours, required=embargo_required)
    return {"ok": True, "embargo_tag": tag}


def tag_metric(name: str, *, leak_unchecked: bool) -> str:
    if leak_unchecked:
        return f"{name}:{LEAK_TAG}"
    return name


def block_bootstrap_means(
    values: Sequence[float],
    *,
    block_size: int,
    n_boot: int = 200,
    seed: int = 0,
) -> list[float]:
    """Bootstrap par blocs (AUDIT-7). IC non-standard percentile — documenté."""
    if block_size < 1:
        raise ValueError("block_size < 1")
    vals = [float(v) for v in values]
    if not vals:
        return []
    rng = random.Random(seed)
    n = len(vals)
    means: list[float] = []
    for _ in range(int(n_boot)):
        sample: list[float] = []
        while len(sample) < n:
            start = rng.randrange(0, max(1, n - block_size + 1))
            sample.extend(vals[start : start + block_size])
        sample = sample[:n]
        means.append(statistics.fmean(sample))
    return means
