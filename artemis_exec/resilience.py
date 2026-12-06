"""Bounded retry / backoff on a simulated clock. Never confirms PnL on a temporary error."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from artemis_fin.books import STALE_SEC, confirmed_pnl_usd
from artemis_exec.errors import ClassifiedError, classify_error

NEAR_STOP_SOL_M = 0.80
BLIND_STREAK = 3
BACKOFF_TICKS = (1, 2)
RETRY_AFTER_CAP = 2


@dataclass
class QuoteAttempt:
    status: str
    error_class: str
    retry_in_ticks: int
    give_up: bool
    http_status: int | None
    sol_m: float | None
    out_lamports: float | None
    amount_quoted: float | None
    balance: float | None
    impact_pct: float | None
    quote_ts: float | None
    sellable_frac: float | None
    retry_after: int | None
    confirmed_pnl: float | None = None
    flags: list[str] = field(default_factory=list)


def _f(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sol_m(payload: Mapping[str, Any] | None) -> float | None:
    if not payload:
        return None
    direct = _f(payload.get("sol_m"))
    if direct is not None:
        return direct
    out = _f(payload.get("out_lamports"))
    cost = _f(payload.get("cost_lamports"))
    amount = _f(payload.get("amount_quoted"))
    balance = _f(payload.get("balance"))
    if out is None or cost is None or cost <= 0:
        return None
    if amount and amount > 0 and balance and balance > amount:
        return (out * (balance / amount)) / cost
    return out / cost


def _sellable_frac(payload: Mapping[str, Any] | None) -> float | None:
    if not payload:
        return None
    direct = _f(payload.get("sellable_frac"))
    if direct is not None:
        return direct
    amount = _f(payload.get("amount_quoted"))
    balance = _f(payload.get("balance"))
    if amount is None or balance is None or balance <= 0:
        return None
    return amount / balance


def backoff_ticks(
    classified: ClassifiedError,
    retry_count: int,
    *,
    retry_after: int | None,
    cap_near_stop: bool,
) -> tuple[int, bool]:
    """Return (cooldown_ticks, give_up_this_incident). Position stays eligible later."""
    if not classified.retry:
        return 0, True
    max_r = classified.max_retries
    if retry_count >= max_r:
        return 1 if cap_near_stop else min(BACKOFF_TICKS[-1], RETRY_AFTER_CAP), True
    default = BACKOFF_TICKS[min(retry_count, len(BACKOFF_TICKS) - 1)]
    wait = default
    if retry_after is not None:
        wait = max(0, int(retry_after))
    wait = min(wait, RETRY_AFTER_CAP)
    if cap_near_stop:
        wait = min(wait, 1)
    if wait == 0:
        wait = 1
    return wait, False


def attempt_quote(
    payload: Mapping[str, Any] | None,
    *,
    now: float,
    retry_count: int,
    last_sol_m: float | None,
    last_quote_ts: float | None,
    stale_sec: float = STALE_SEC,
    blind_near_stop: bool = False,
) -> QuoteAttempt:
    classified = classify_error(payload, now=now, stale_sec=stale_sec)
    ra = payload.get("retry_after") if payload else None
    try:
        ra_i = int(ra) if ra is not None else None
    except (TypeError, ValueError):
        ra_i = None
    near = bool(blind_near_stop) or (last_sol_m is not None and last_sol_m <= NEAR_STOP_SOL_M)
    wait, give_up = backoff_ticks(classified, retry_count, retry_after=ra_i, cap_near_stop=near)

    sol_m = None
    out = None
    amount = None
    balance = None
    impact = None
    ts = None
    frac = None
    flags: list[str] = []
    if classified.quote_status in {"ok", "partial", "unsellable"} and payload:
        sol_m = _sol_m(payload) if classified.quote_status != "unsellable" else _sol_m(payload)
        out = _f(payload.get("out_lamports"))
        amount = _f(payload.get("amount_quoted"))
        balance = _f(payload.get("balance"))
        impact = _f(payload.get("impact_pct") if payload.get("impact_pct") is not None else payload.get("priceImpactPct"))
        ts = _f(payload.get("quote_ts"))
        if ts is None and classified.quote_status in {"ok", "partial"}:
            ts = float(now)
        frac = _sellable_frac(payload)
        if classified.quote_status == "unsellable":
            frac = 0.0
            sol_m = None
            flags.append("invendable")
    elif payload:
        frac = _sellable_frac(payload)

    if classified.error_class == "temporary":
        flags.append("temporary")
    if classified.error_class == "incoherent":
        flags.append("incoherent")

    # Never a confirmed loss/gain on a quote attempt. Fill is a later event.
    pnl = confirmed_pnl_usd(
        {
            "out_lamports": None,
            "cost_lamports": payload.get("cost_lamports") if payload else None,
            "size_usd": payload.get("size_usd") if payload else None,
        }
    )

    return QuoteAttempt(
        status=classified.quote_status,
        error_class=classified.error_class,
        retry_in_ticks=wait,
        give_up=give_up,
        http_status=classified.http_status,
        sol_m=sol_m,
        out_lamports=out,
        amount_quoted=amount,
        balance=balance,
        impact_pct=impact,
        quote_ts=ts,
        sellable_frac=frac,
        retry_after=ra_i,
        confirmed_pnl=pnl,
        flags=flags,
    )
