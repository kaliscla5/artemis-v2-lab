"""Frozen V1 exit rules. Copied from seed/real_exec.py + launcher constants.

should_exit_multiple is the only sale decision. Thresholds are the executed
demo launcher (lancer_demo_exec.py), not sim_rules PUMP_* paper path.
No env reads. No network.
"""

from __future__ import annotations

from typing import Any, Mapping

# lancer_demo_exec.py (executed process). Do not retune.
HARD_STOP = 0.65
TRAIL_ARM = 1.30
TRAIL_DROP = 0.22
TRAIL_TIGHT_PEAK = 2.0
TRAIL_DROP_HOT = 0.12
TAKE_PROFIT = 2.0
MIDHOLD_DUST_SOL_M = 0.05
MIDHOLD_MIN_SELLABLE_FRAC = 0.05

_TAKE_PROFIT_UNSET = object()


def should_exit_multiple(
    multiple,
    peak_multiple,
    hard_stop=None,
    trail_arm=None,
    trail_drop=None,
    take_profit=_TAKE_PROFIT_UNSET,
):
    """Stop / trail / optional target on a SOL (or listed) multiple.

    Copy of seed/real_exec.py should_exit_multiple. Defaults here are the
    executed launcher, not PUMP_* (chain/listed path).
    """
    if hard_stop is None:
        hard_stop = HARD_STOP
    if trail_arm is None:
        trail_arm = TRAIL_ARM
    if trail_drop is None:
        trail_drop = TRAIL_DROP
    if take_profit is _TAKE_PROFIT_UNSET:
        take_profit = TAKE_PROFIT
    try:
        multiple = float(multiple)
        peak = float(peak_multiple or multiple)
    except (TypeError, ValueError):
        return None, 1.0
    if multiple > peak:
        peak = multiple
    if multiple <= hard_stop:
        return "stop", peak
    if peak >= trail_arm and multiple <= peak * (1.0 - trail_drop):
        return "repli", peak
    if take_profit is not None and multiple >= float(take_profit):
        return "profit", peak
    return None, peak


def trail_drop_for_peak(peak: float) -> float:
    """Copy of real_exec._base_trail_drop_for_peak with frozen launcher values."""
    drop = TRAIL_DROP
    try:
        pk = float(peak or 0)
    except (TypeError, ValueError):
        pk = 0.0
    if pk >= TRAIL_TIGHT_PEAK:
        return min(drop, TRAIL_DROP_HOT)
    return drop


def decide_exit(multiple: float, peak_multiple: float) -> tuple[str | None, float]:
    """Launcher call-site: same args as sol_exit_base."""
    drop = trail_drop_for_peak(peak_multiple)
    return should_exit_multiple(
        multiple,
        peak_multiple,
        hard_stop=HARD_STOP,
        trail_arm=TRAIL_ARM,
        trail_drop=drop,
        take_profit=TAKE_PROFIT,
    )


def midhold_emergency_reason(snap: Mapping[str, Any] | None) -> str | None:
    """Copy of real_exec._midhold_emergency_reason with frozen 0.05 thresholds."""
    if not isinstance(snap, dict):
        return None
    dust_thr = MIDHOLD_DUST_SOL_M
    sf_thr = MIDHOLD_MIN_SELLABLE_FRAC
    try:
        sf = snap.get("sellable_frac")
        if sf is not None and float(sf) <= sf_thr:
            return "midhold_unsellable"
    except (TypeError, ValueError):
        pass
    marks = snap.get("marks") or {}
    for key in ("1", "1.0", "0.5"):
        mark = marks.get(key)
        if not isinstance(mark, dict):
            continue
        reason = mark.get("reason")
        if reason == "unsellable" or (
            mark.get("ok") is False and reason in {"unsellable", "dust"}
        ):
            return "midhold_unsellable"
        sol_m = mark.get("sol_m")
        if sol_m is None:
            continue
        try:
            if float(sol_m) <= dust_thr:
                return "midhold_dust"
        except (TypeError, ValueError):
            continue
    return None
