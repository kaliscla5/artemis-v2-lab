"""Pure ledger. Formulas copied from real_exec / audit.pnl — no import of those modules.

STALE_SEC=30 is a lab hypothesis (plan §4.1 / §11.3), not a live kill threshold.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

# Hypothesis for lab reports only. Does not replace DEMO_KILL_* or dust 0.05 / 0.15.
STALE_SEC = 30.0
LAMPORTS_PER_SOL = 1_000_000_000.0


def quote_is_missing_route(exc: BaseException) -> bool:
    """Copy of real_exec.quote_is_missing_route (executed bytes). No HTTP."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status in {429, 500, 502, 503, 504}:
        return False
    if status == 400:
        return True
    text = str(exc).lower()
    if "429" in text or "too many requests" in text or "timeout" in text or "timed out" in text:
        return False
    return "route" in text or "outamount" in text


def _f(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def pnl_proxy_usd(row: Mapping[str, Any]) -> float | None:
    """Copy of real_exec._closed_pnl_usd: (sol_multiple - 1) * size_usd."""
    try:
        mult = float(row.get("sol_multiple"))
        size = float(row.get("size_usd") or 0)
    except (TypeError, ValueError):
        return None
    if mult < 0 or size <= 0:
        return None
    return (mult - 1.0) * size


def confirmed_pnl_usd(row: Mapping[str, Any]) -> float | None:
    """Fill-backed PnL. None if out/cost/size missing — including sol_multiple==0."""
    out = _f(row.get("out_lamports"))
    cost = _f(row.get("cost_lamports"))
    size = _f(row.get("size_usd"))
    if out is None or cost is None or size is None:
        return None
    if cost <= 0 or size <= 0 or out < 0:
        return None
    return round((out / cost - 1.0) * size, 10)


def classify_quote(mark: Mapping[str, Any] | None, now: float, stale_sec: float = STALE_SEC) -> str:
    """ok | partial | unsellable | stale | unpriced. 429/5xx/timeout are unpriced."""
    if not mark:
        return "unpriced"
    exc = mark.get("error")
    if isinstance(exc, BaseException):
        if quote_is_missing_route(exc):
            return "unsellable"
        return "unpriced"
    status = mark.get("http_status")
    if status in {429, 500, 502, 503, 504}:
        return "unpriced"
    if status == 400:
        return "unsellable"
    reason = str(mark.get("reason") or "").lower()
    if reason in {"unsellable", "no_route", "missing_route"}:
        return "unsellable"
    if mark.get("sellable") == 0 or mark.get("amount_quoted") == 0:
        if mark.get("ok") is False or reason == "unsellable":
            return "unsellable"
    out = _f(mark.get("out_lamports"))
    if out is None:
        return "unpriced"
    ts = _f(mark.get("quote_ts"))
    if ts is not None and float(now) - ts > float(stale_sec):
        return "stale"
    amount = _f(mark.get("amount_quoted"))
    balance = _f(mark.get("balance"))
    if amount is not None and balance is not None and amount > 0 and amount < balance:
        return "partial"
    return "ok"


@dataclass
class Liquidation:
    position_id: str
    status: str
    cost_usd: float
    liq_quoted_usd: float | None
    liq_scaled_est_usd: float | None
    liq_cons_usd: float | None
    latent_usd: float | None
    latent_cons_usd: float | None
    impact_pct: float | None
    fee_usd: float | None
    slippage_usd: float | None
    flags: list[str] = field(default_factory=list)


@dataclass
class Books:
    cash_usd: float | None
    equity_cost: float | None
    equity_liq: float | None
    equity_cons: float | None
    equity_liq_partial: bool
    equity_cons_partial: bool
    unpriced_cost_usd: float
    unsellable_cost_usd: float
    stale_cost_usd: float
    statuses: dict[str, str]
    gap_usd: float | None
    gap_status: str | None
    liquidations: list[Liquidation]


def _lamports_usd(lamports: float | None, sol_price_usd: float | None) -> float | None:
    if lamports is None or sol_price_usd is None:
        return None
    return (lamports / LAMPORTS_PER_SOL) * sol_price_usd


def liquidation_usd(
    position: Mapping[str, Any],
    mark: Mapping[str, Any] | None,
    now: float,
    stale_sec: float = STALE_SEC,
) -> Liquidation:
    pid = str(position.get("position_id") or position.get("mint") or position.get("symbol") or "")
    cost = _f(position.get("size_usd")) or 0.0
    status = classify_quote(mark, now, stale_sec=stale_sec)
    flags: list[str] = []
    quoted = None
    scaled = None
    cons = None
    impact = None
    fee = None
    sol_px = _f((mark or {}).get("sol_price_usd")) if mark else None
    if mark:
        impact = _f(mark.get("impact_pct") if mark.get("impact_pct") is not None else mark.get("priceImpactPct"))
        fee_lamports = _f(mark.get("fee_lamports"))
        fee_sol = _f(mark.get("fee"))
        if fee_lamports is not None:
            fee = _lamports_usd(fee_lamports, sol_px)
        elif fee_sol is not None:
            fee = fee_sol * sol_px if sol_px is not None else None
        out = _f(mark.get("out_lamports"))
        amount = _f(mark.get("amount_quoted"))
        balance = _f(mark.get("balance") if mark.get("balance") is not None else position.get("token_amount_raw"))
        if status in {"ok", "partial", "stale"} and out is not None:
            raw_quoted = _lamports_usd(out, sol_px)
            if status == "stale":
                quoted = None
            else:
                quoted = raw_quoted
            if amount and amount > 0 and balance and balance > amount:
                scaled = _lamports_usd(out * (balance / amount), sol_px)
            elif status == "ok":
                scaled = quoted
            elif status == "partial" and raw_quoted is not None:
                scaled = _lamports_usd(out * (balance / amount), sol_px) if amount and balance else None
    if status == "ok":
        if quoted is not None:
            if impact is not None:
                cons = max(0.0, quoted * (1.0 - max(impact, 0.0)))
            else:
                cons = quoted
                flags.append("impact_unknown")
    elif status == "partial":
        cons = quoted
        flags.append("partial_route")
    elif status == "unsellable":
        quoted = 0.0
        cons = 0.0
        flags.append("invendable")
        flags.append("risk_mark")
    latent = (quoted - cost) if quoted is not None and status in {"ok", "partial"} else None
    latent_cons = (cons - cost) if cons is not None else None
    return Liquidation(
        position_id=pid,
        status=status,
        cost_usd=cost,
        liq_quoted_usd=quoted,
        liq_scaled_est_usd=scaled,
        liq_cons_usd=cons,
        latent_usd=latent,
        latent_cons_usd=latent_cons,
        impact_pct=impact,
        fee_usd=fee,
        slippage_usd=None,
        flags=flags,
    )


def cash_usd(state: Mapping[str, Any], sol_price_usd: float | None = None) -> float | None:
    lamports = _f(state.get("sol_lamports"))
    px = sol_price_usd if sol_price_usd is not None else _f(state.get("sol_price_usd"))
    priced = _lamports_usd(lamports, px)
    if priced is not None:
        return priced
    journal = _f(state.get("sol_usd"))
    return journal


def next_peak(prev: float | None, equity: float | None, *, allow_update: bool) -> float | None:
    if prev is None:
        prev = 0.0
    if equity is None:
        return prev
    if not allow_update:
        return prev
    return max(prev, equity)


def drawdown(peak: float | None, equity: float | None) -> float | None:
    if peak is None or equity is None:
        return None
    return max(0.0, peak - equity)


def equity_books(
    state: Mapping[str, Any],
    marks: Mapping[str, Mapping[str, Any] | None],
    now: float,
    *,
    stale_sec: float = STALE_SEC,
    bankroll_start_usd: float | None = None,
    sol_price_usd: float | None = None,
) -> Books:
    cash = cash_usd(state, sol_price_usd=sol_price_usd)
    liquidations: list[Liquidation] = []
    statuses: dict[str, str] = {}
    cost_sum = 0.0
    quoted_sum = 0.0
    cons_sum = 0.0
    unpriced_cost = 0.0
    unsellable_cost = 0.0
    stale_cost = 0.0
    partial = False
    for pos in state.get("positions") or []:
        if not isinstance(pos, dict):
            continue
        pid = str(pos.get("position_id") or pos.get("mint") or pos.get("symbol") or "")
        mark = marks.get(pid) if pid in marks else marks.get(str(pos.get("mint") or ""))
        row = liquidation_usd(pos, mark, now, stale_sec=stale_sec)
        liquidations.append(row)
        statuses[pid] = row.status
        cost_sum += row.cost_usd
        if row.status in {"ok", "partial"} and row.liq_quoted_usd is not None:
            quoted_sum += row.liq_quoted_usd
        if row.liq_cons_usd is not None:
            cons_sum += row.liq_cons_usd
        if row.status in {"stale", "unpriced", "unsellable"}:
            partial = True
        if row.status == "unpriced":
            unpriced_cost += row.cost_usd
        elif row.status == "unsellable":
            unsellable_cost += row.cost_usd
        elif row.status == "stale":
            stale_cost += row.cost_usd
    equity_cost = None if cash is None else cash + cost_sum
    equity_liq = None if cash is None else cash + quoted_sum
    equity_cons = None if cash is None else cash + cons_sum
    confirmed_sum = 0.0
    confirmed_n = 0
    for closed in state.get("closed") or []:
        if not isinstance(closed, dict):
            continue
        pnl = confirmed_pnl_usd(closed)
        if pnl is None:
            continue
        confirmed_sum += pnl
        confirmed_n += 1
    gap = None
    gap_status = None
    if equity_cost is not None and bankroll_start_usd is not None:
        gap = equity_cost - (float(bankroll_start_usd) + confirmed_sum)
        if abs(gap) > 1e-9:
            gap_status = "accounting_gap"
    return Books(
        cash_usd=cash,
        equity_cost=equity_cost,
        equity_liq=equity_liq,
        equity_cons=equity_cons,
        equity_liq_partial=partial,
        equity_cons_partial=partial,
        unpriced_cost_usd=unpriced_cost,
        unsellable_cost_usd=unsellable_cost,
        stale_cost_usd=stale_cost,
        statuses=statuses,
        gap_usd=gap,
        gap_status=gap_status,
        liquidations=liquidations,
    )
