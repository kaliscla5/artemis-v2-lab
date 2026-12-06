"""Kill-switch shadow. Mirrors live cost path; conservative path is observation only.

Does not write state. Does not change DEMO_KILL_* thresholds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from artemis_fin.books import (
    STALE_SEC,
    confirmed_pnl_usd,
    drawdown,
    equity_books,
    next_peak,
    pnl_proxy_usd,
)

# Same numbers as lancer_demo_exec.py (executed process). Not retuned.
DEFAULT_DAILY = 120.0
DEFAULT_DD = 120.0
DEFAULT_STREAK = 6


@dataclass(frozen=True)
class KillThresholds:
    daily_loss_usd: float = DEFAULT_DAILY
    session_dd_usd: float = DEFAULT_DD
    loss_streak: int = DEFAULT_STREAK


@dataclass
class KillView:
    tripped_cost: bool
    reason_cost: str | None
    dd_cost: float | None
    peak_cost: float | None
    equity_cost: float | None
    daily_proxy: float | None
    streak_proxy: int
    daily_confirmed: float | None
    dd_cons: float | None
    peak_cons: float | None
    equity_cons: float | None
    streak_confirmed: int
    tripped_cons: bool | None
    unpriced_n: int
    stale_n: int
    unsellable_n: int
    shadow_only: bool
    books_partial: bool


def _closed_ts(row: Mapping[str, Any]) -> float | None:
    # Copy of real_exec._closed_ts
    for key in ("closed_at", "close_ts", "ts"):
        val = row.get(key)
        if val is None:
            continue
        try:
            return float(val)
        except (TypeError, ValueError):
            continue
    return None


def daily_proxy_usd(closed: list | None, now: float) -> float | None:
    cutoff = float(now) - 86400.0
    total = 0.0
    n = 0
    for row in closed or []:
        if not isinstance(row, dict):
            continue
        ts = _closed_ts(row)
        if ts is None or ts < cutoff:
            continue
        pnl = pnl_proxy_usd(row)
        if pnl is None:
            continue
        total += pnl
        n += 1
    return total if n else 0.0


def daily_confirmed_usd(closed: list | None, now: float) -> float | None:
    cutoff = float(now) - 86400.0
    total = 0.0
    n = 0
    for row in closed or []:
        if not isinstance(row, dict):
            continue
        ts = _closed_ts(row)
        if ts is None or ts < cutoff:
            continue
        pnl = confirmed_pnl_usd(row)
        if pnl is None:
            continue
        total += pnl
        n += 1
    return total if n else 0.0


def loss_streak_proxy(closed: list | None) -> int:
    # Copy of real_exec.loss_streak_count (sol_multiple < 1).
    streak = 0
    for row in reversed(list(closed or [])):
        if not isinstance(row, dict):
            break
        try:
            mult = float(row.get("sol_multiple"))
        except (TypeError, ValueError):
            break
        if mult < 1.0:
            streak += 1
        else:
            break
    return streak


def loss_streak_confirmed(closed: list | None) -> int:
    streak = 0
    for row in reversed(list(closed or [])):
        if not isinstance(row, dict):
            break
        pnl = confirmed_pnl_usd(row)
        if pnl is None:
            break
        if pnl < 0:
            streak += 1
        else:
            break
    return streak


def kill_view(
    state: Mapping[str, Any],
    marks: Mapping[str, Mapping[str, Any] | None],
    now: float,
    thresholds: KillThresholds | None = None,
    *,
    stale_sec: float = STALE_SEC,
    sol_price_usd: float | None = None,
    bankroll_start_usd: float | None = None,
) -> KillView:
    """Pure. Live trip uses cost+proxy. Conservative trip is shadow_only."""
    thr = thresholds or KillThresholds()
    books = equity_books(
        state,
        marks,
        now,
        stale_sec=stale_sec,
        bankroll_start_usd=bankroll_start_usd,
        sol_price_usd=sol_price_usd,
    )
    closed = list(state.get("closed") or [])
    daily_proxy = daily_proxy_usd(closed, now)
    daily_conf = daily_confirmed_usd(closed, now)
    streak_p = loss_streak_proxy(closed)
    streak_c = loss_streak_confirmed(closed)

    try:
        peak_cost_prev = float(state.get("kill_peak_equity_usd") or 0)
    except (TypeError, ValueError):
        peak_cost_prev = 0.0
    peak_cost = next_peak(peak_cost_prev, books.equity_cost, allow_update=True)
    dd_cost = drawdown(peak_cost, books.equity_cost)

    incomplete = any(s in {"unpriced", "stale"} for s in books.statuses.values())
    try:
        peak_cons_prev = float(state.get("kill_peak_cons_usd") or 0)
    except (TypeError, ValueError):
        peak_cons_prev = 0.0
    peak_cons = next_peak(peak_cons_prev, books.equity_cons, allow_update=not incomplete)
    dd_cons = None if incomplete else drawdown(peak_cons, books.equity_cons)

    unpriced_n = sum(1 for s in books.statuses.values() if s == "unpriced")
    stale_n = sum(1 for s in books.statuses.values() if s == "stale")
    unsellable_n = sum(1 for s in books.statuses.values() if s == "unsellable")

    tripped_cost = False
    reason_cost = None
    if thr.daily_loss_usd > 0 and daily_proxy is not None and daily_proxy <= -abs(thr.daily_loss_usd):
        tripped_cost = True
        reason_cost = "kill_daily_loss"
    elif thr.session_dd_usd > 0 and dd_cost is not None and dd_cost >= abs(thr.session_dd_usd):
        tripped_cost = True
        reason_cost = "kill_session_dd"
    elif thr.loss_streak > 0 and streak_p >= int(thr.loss_streak):
        tripped_cost = True
        reason_cost = "kill_loss_streak"

    tripped_cons: bool | None
    if dd_cons is None:
        tripped_cons = None
    else:
        tripped_cons = False
        if thr.daily_loss_usd > 0 and daily_conf is not None and daily_conf <= -abs(thr.daily_loss_usd):
            tripped_cons = True
        elif thr.session_dd_usd > 0 and dd_cons >= abs(thr.session_dd_usd):
            tripped_cons = True
        elif thr.loss_streak > 0 and streak_c >= int(thr.loss_streak):
            tripped_cons = True

    return KillView(
        tripped_cost=tripped_cost,
        reason_cost=reason_cost,
        dd_cost=dd_cost,
        peak_cost=peak_cost,
        equity_cost=books.equity_cost,
        daily_proxy=daily_proxy,
        streak_proxy=streak_p,
        daily_confirmed=daily_conf,
        dd_cons=dd_cons,
        peak_cons=peak_cons,
        equity_cons=books.equity_cons,
        streak_confirmed=streak_c,
        tripped_cons=tripped_cons,
        unpriced_n=unpriced_n,
        stale_n=stale_n,
        unsellable_n=unsellable_n,
        shadow_only=True,
        books_partial=books.equity_cons_partial,
    )
