"""Order positions for MARK spend. Does not change sale thresholds."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from artemis_exec.exit_rules import TRAIL_ARM

STARVE_BONUS = 15
STARVE_TICKS_CAP = 10
NEAR_SL = 0.70
NEAR_TP = 1.90
DUST_FRAC = 0.05


def urgency_score(pos: Mapping[str, Any], *, now_s: float, stale_sec: float = 30.0) -> float:
    status = str(pos.get("last_status") or "unpriced")
    frac = pos.get("sellable_frac")
    try:
        frac_f = float(frac) if frac is not None else None
    except (TypeError, ValueError):
        frac_f = None
    last_sol = pos.get("last_sol_m")
    try:
        last_sol_f = float(last_sol) if last_sol is not None else None
    except (TypeError, ValueError):
        last_sol_f = None
    try:
        peak = float(pos.get("peak_multiple") or 0.0)
    except (TypeError, ValueError):
        peak = 0.0
    try:
        size = float(pos.get("size_usd") or 0.0)
    except (TypeError, ValueError):
        size = 0.0
    try:
        streak = int(pos.get("temp_fail_streak") or 0)
    except (TypeError, ValueError):
        streak = 0
    try:
        starved = int(pos.get("starved_ticks") or 0)
    except (TypeError, ValueError):
        starved = 0
    starved = min(max(starved, 0), STARVE_TICKS_CAP)
    age = None
    ts = pos.get("last_quote_ts")
    try:
        if ts is not None:
            age = float(now_s) - float(ts)
    except (TypeError, ValueError):
        age = None

    score = 0.0
    if status == "unsellable" or (frac_f is not None and frac_f <= DUST_FRAC):
        score += 100
    if pos.get("blind_near_stop"):
        score += 90
    if last_sol_f is not None and last_sol_f <= NEAR_SL:
        score += 80
    if peak >= TRAIL_ARM:
        score += 70
    if last_sol_f is not None and last_sol_f >= NEAR_TP:
        score += 60
    if (age is not None and age > stale_sec) or status in {"stale", "unpriced"}:
        score += 50
    if streak >= 2:
        score += 40
    score += size / 10.0
    score += STARVE_BONUS * starved
    return score


def sort_positions(
    positions: Sequence[Mapping[str, Any]],
    *,
    now_s: float,
    stale_sec: float = 30.0,
) -> list[Mapping[str, Any]]:
    """Highest urgency first. Ties: size_usd desc, opened_at asc."""

    def key(pos: Mapping[str, Any]) -> tuple:
        try:
            size = float(pos.get("size_usd") or 0.0)
        except (TypeError, ValueError):
            size = 0.0
        try:
            opened = float(pos.get("opened_at") or 0.0)
        except (TypeError, ValueError):
            opened = 0.0
        return (-urgency_score(pos, now_s=now_s, stale_sec=stale_sec), -size, opened)

    return sorted(positions, key=key)
