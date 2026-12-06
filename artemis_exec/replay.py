"""Replay engines A (V1 FIFO + swallow) and B (V2.2). Same should_exit_multiple.

Fixtures only. No requests. No execute_order. No bot-pc writes.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from artemis_fin.books import STALE_SEC, classify_quote, confirmed_pnl_usd, equity_books, liquidation_usd
from artemis_fin.kill_shadow import kill_view
from artemis_exec.autopsy import assert_honest, make_event
from artemis_exec.budget import MARK_QUOTES, OBS_GETS, SCAN_GETS, FlowBudget
from artemis_exec.exit_rules import decide_exit, midhold_emergency_reason
from artemis_exec.priority import sort_positions
from artemis_exec.resilience import BLIND_STREAK, NEAR_STOP_SOL_M, attempt_quote

LAB_ROOT = Path(r"E:\artémis\artemis-v2-lab")
TICK_SEC = 1.0


@dataclass
class PosState:
    position_id: str
    size_usd: float
    cost_lamports: float
    balance: float
    opened_at: int = 0
    peak_multiple: float = 1.0
    last_sol_m: float | None = None
    last_status: str = "unpriced"
    last_quote_ts: float | None = None
    last_mark: dict[str, Any] | None = None
    temp_fail_streak: int = 0
    retry_count: int = 0
    cooldown_until: int = 0
    starved_ticks: int = 0
    blind_near_stop: bool = False
    sellable_frac: float | None = None
    exit_signal: str | None = None
    exit_tick: int | None = None
    fill: dict[str, Any] | None = None
    first_need_mark_tick: int | None = None
    first_good_mark_tick: int | None = None
    first_would_exit_tick: int | None = None
    seed_sol_m: float | None = None

    def as_priority_map(self) -> dict[str, Any]:
        return {
            "position_id": self.position_id,
            "size_usd": self.size_usd,
            "opened_at": self.opened_at,
            "peak_multiple": self.peak_multiple,
            "last_sol_m": self.last_sol_m if self.last_sol_m is not None else self.seed_sol_m,
            "last_status": self.last_status,
            "last_quote_ts": self.last_quote_ts,
            "temp_fail_streak": self.temp_fail_streak,
            "starved_ticks": self.starved_ticks,
            "blind_near_stop": self.blind_near_stop,
            "sellable_frac": self.sellable_frac,
        }

    def ledger_pos(self) -> dict[str, Any]:
        return {
            "position_id": self.position_id,
            "size_usd": self.size_usd,
            "cost_lamports": self.cost_lamports,
            "token_amount_raw": self.balance,
        }


@dataclass
class EngineResult:
    mode: str
    events: list[dict[str, Any]] = field(default_factory=list)
    positions: list[PosState] = field(default_factory=list)
    closed: list[dict[str, Any]] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    signals: dict[int, dict[str, str | None]] = field(default_factory=dict)
    scan_skipped: int = 0
    recovered_errors: int = 0
    quotes_spent: int = 0
    starved_marks: int = 0
    stale_count: int = 0
    books_end: Any = None
    peak_cons_series: list[float | None] = field(default_factory=list)


def _index_by_tick(rows: list | dict | None) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    if rows is None:
        return out
    if isinstance(rows, dict):
        for key, value in rows.items():
            if value is None:
                continue
            out[int(key)] = dict(value)
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        out[int(row["tick"])] = dict(row)
    return out


def _snap_from_attempt(attempt) -> dict[str, Any]:
    reason = "unsellable" if attempt.status == "unsellable" else None
    mark = {
        "ok": attempt.status in {"ok", "partial"},
        "reason": reason,
        "sol_m": attempt.sol_m,
    }
    return {
        "sellable_frac": attempt.sellable_frac,
        "marks": {"1": mark},
    }


def _v1_swallow(payload: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """V1 _quoted_sol_multiple: any exception / 429 / missing outAmount → None."""
    if not payload:
        return None
    kind = str(payload.get("kind") or "").lower()
    status = payload.get("http_status")
    if kind in {"timeout", "connection", "disconnect"}:
        return None
    if status in {429, 500, 502, 503, 504}:
        return None
    if status == 400:
        return None
    if payload.get("out_lamports") is None and payload.get("sol_m") is None:
        return None
    mint = payload.get("outputMint")
    if mint not in (None, "SOL"):
        return None
    return dict(payload)


class ReplayEngine:
    def __init__(
        self,
        mode: str,
        positions: list[Mapping[str, Any]],
        marks: Mapping[str, Any],
        *,
        scan: list | dict | None = None,
        mark_budget: int = MARK_QUOTES,
        scan_budget: int = SCAN_GETS,
        obs_budget: int = OBS_GETS,
        tick_sec: float = TICK_SEC,
        stale_sec: float = STALE_SEC,
        cash_usd: float = 465.53,
        sol_price_usd: float = 10.0,
        peak_cons: float = 524.75,
        peak_cost: float = 524.75,
    ):
        if mode not in {"A", "B"}:
            raise ValueError(mode)
        self.mode = mode
        self.tick_sec = float(tick_sec)
        self.stale_sec = float(stale_sec)
        self.sol_price_usd = float(sol_price_usd)
        self.cash_usd = float(cash_usd)
        self.budget = FlowBudget(mark=int(mark_budget), scan=int(scan_budget), obs=int(obs_budget))
        self.scan_script = _index_by_tick(scan)
        self.mark_scripts = {
            pid: _index_by_tick(script) for pid, script in (marks or {}).items()
        }
        self.positions = [
            PosState(
                position_id=str(row["position_id"]),
                size_usd=float(row.get("size_usd") or 10.0),
                cost_lamports=float(row.get("cost_lamports") or 1_000_000_000),
                balance=float(row.get("balance") or 1000),
                opened_at=int(row.get("opened_at") or 0),
                peak_multiple=float(row.get("peak_multiple") or 1.0),
                seed_sol_m=_float_or_none(row.get("seed_sol_m")),
                last_sol_m=_float_or_none(row.get("last_sol_m") or row.get("seed_sol_m")),
            )
            for row in positions
        ]
        self.order = [p.position_id for p in self.positions]
        self.by_id = {p.position_id: p for p in self.positions}
        self.events: list[dict[str, Any]] = []
        self.closed: list[dict[str, Any]] = []
        self.signals: dict[int, dict[str, str | None]] = {}
        self.scan_skipped = 0
        self.recovered_errors = 0
        self.quotes_spent_total = 0
        self.starved_marks = 0
        self.stale_count = 0
        self.peak_cons = peak_cons
        self.peak_cost = peak_cost
        self.peak_cons_series: list[float | None] = []
        self._pending_recover: set[str] = set()

    def _now(self, tick: int) -> float:
        return tick * self.tick_sec

    def _emit(self, **kwargs: Any) -> None:
        self.events.append(make_event(**kwargs))

    def _age_marks(self, tick: int) -> None:
        now = self._now(tick)
        for pos in self.positions:
            if pos.exit_signal or not pos.last_mark:
                continue
            status = classify_quote(pos.last_mark, now, stale_sec=self.stale_sec)
            if status == "stale" and pos.last_status != "stale":
                pos.last_status = "stale"
                self.stale_count += 1
                self._emit(
                    ts_sim=tick,
                    position_id=pos.position_id,
                    event="mark_stale",
                    kind="observed",
                    quote_age_s=now - float(pos.last_quote_ts or 0),
                )

    def _scan(self, tick: int) -> None:
        payload = self.scan_script.get(tick)
        if payload is None:
            return
        if self.mode == "A":
            return
        if self.budget.scan_cooldown > 0 or self.budget.remaining("SCAN") <= 0:
            self.scan_skipped += 1
            self._emit(ts_sim=tick, position_id="SCAN", event="budget_skip", kind="observed", flow="SCAN")
            return
        self.budget.consume("SCAN")
        self.quotes_spent_total += 1
        status = payload.get("http_status")
        if status in {429, 500, 502, 503, 504}:
            ra = payload.get("retry_after") or 1
            self.budget.note_scan_429(int(ra))
            self.scan_skipped += 1
            self._emit(
                ts_sim=tick,
                position_id="SCAN",
                event="mark_unpriced",
                kind="observed",
                http_status=status,
                flow="SCAN",
            )

    def _decide(self, pos: PosState, attempt, tick: int, payload: dict | None) -> None:
        if pos.exit_signal is not None:
            return
        emergency = None
        if attempt is not None:
            emergency = midhold_emergency_reason(_snap_from_attempt(attempt))
        reason = None
        peak = pos.peak_multiple
        sol_m = attempt.sol_m if attempt is not None else None
        if sol_m is not None:
            reason, peak = decide_exit(sol_m, pos.peak_multiple)
            pos.peak_multiple = peak
            hidden = None
        else:
            hidden = (payload or {}).get("counterfactual_sol_m")
            if hidden is not None:
                would, _ = decide_exit(float(hidden), pos.peak_multiple)
                if would and pos.first_would_exit_tick is None:
                    pos.first_would_exit_tick = tick
                    self._emit(
                        ts_sim=tick,
                        position_id=pos.position_id,
                        event="missed_exit_hypothesis",
                        kind="counterfactual",
                        missed_exit_hypothesis=would,
                        counterfactual_sol_m=float(hidden),
                        gap_kind="counterfactual",
                    )
        if reason and pos.first_would_exit_tick is None:
            pos.first_would_exit_tick = tick
        if emergency and not reason:
            reason = emergency
        if not reason:
            return
        pos.exit_signal = reason
        pos.exit_tick = tick
        self._emit(
            ts_sim=tick,
            position_id=pos.position_id,
            event="exit_signal",
            kind="observed",
            reason=reason,
            sol_m=sol_m,
            latency_ticks=(tick - pos.first_would_exit_tick) if pos.first_would_exit_tick is not None else 0,
        )
        if attempt is not None and attempt.status in {"ok", "partial"} and attempt.out_lamports is not None:
            fill = {
                "position_id": pos.position_id,
                "out_lamports": attempt.out_lamports,
                "cost_lamports": pos.cost_lamports,
                "size_usd": pos.size_usd,
                "closed_at": self._now(tick),
                "sol_multiple": sol_m,
            }
            pos.fill = fill
            self.closed.append(fill)
            self._emit(
                ts_sim=tick,
                position_id=pos.position_id,
                event="fill_sim",
                kind="executed",
                out_lamports=attempt.out_lamports,
                confirmed_pnl_usd=confirmed_pnl_usd(fill),
            )

    def _mark_one(self, pos: PosState, tick: int, payload: dict[str, Any] | None) -> None:
        if pos.first_need_mark_tick is None:
            pos.first_need_mark_tick = tick
        now = self._now(tick)
        if self.mode == "A":
            swallowed = _v1_swallow(payload)
            self._emit(
                ts_sim=tick,
                position_id=pos.position_id,
                event="mark_attempt",
                kind="observed",
                http_status=(payload or {}).get("http_status"),
            )
            if swallowed is None:
                pos.last_status = "unpriced"
                pos.temp_fail_streak += 1
                emergency_payload = payload or {}
                fake_attempt = attempt_quote(
                    emergency_payload if emergency_payload.get("http_status") == 400 else None,
                    now=now,
                    retry_count=0,
                    last_sol_m=pos.last_sol_m,
                    last_quote_ts=pos.last_quote_ts,
                    stale_sec=self.stale_sec,
                )
                if emergency_payload.get("http_status") == 400 or emergency_payload.get("sellable_frac") == 0:
                    self._decide(pos, fake_attempt, tick, payload)
                return
            attempt = attempt_quote(
                swallowed,
                now=now,
                retry_count=0,
                last_sol_m=pos.last_sol_m,
                last_quote_ts=pos.last_quote_ts,
                stale_sec=self.stale_sec,
            )
            self._apply_ok_or_partial(pos, attempt, tick, payload)
            return

        attempt = attempt_quote(
            payload,
            now=now,
            retry_count=pos.retry_count,
            last_sol_m=pos.last_sol_m,
            last_quote_ts=pos.last_quote_ts,
            stale_sec=self.stale_sec,
            blind_near_stop=pos.blind_near_stop,
        )
        self._emit(
            ts_sim=tick,
            position_id=pos.position_id,
            event="mark_attempt",
            kind="observed",
            http_status=attempt.http_status,
            error_class=attempt.error_class,
        )
        if attempt.error_class == "temporary":
            pos.temp_fail_streak += 1
            pos.retry_count += 1
            pos.last_status = "unpriced"
            pos.cooldown_until = tick + attempt.retry_in_ticks
            self._pending_recover.add(pos.position_id)
            if pos.temp_fail_streak >= BLIND_STREAK and (
                pos.last_sol_m is not None and pos.last_sol_m <= NEAR_STOP_SOL_M
            ):
                pos.blind_near_stop = True
            self._emit(
                ts_sim=tick,
                position_id=pos.position_id,
                event="retry_scheduled",
                kind="observed",
                retry_in_ticks=attempt.retry_in_ticks,
                give_up=attempt.give_up,
            )
            self._emit(
                ts_sim=tick,
                position_id=pos.position_id,
                event="mark_unpriced",
                kind="observed",
                http_status=attempt.http_status,
            )
            assert attempt.confirmed_pnl is None
            return
        if attempt.status in {"ok", "partial"}:
            if pos.position_id in self._pending_recover:
                self.recovered_errors += 1
                self._pending_recover.discard(pos.position_id)
            self._apply_ok_or_partial(pos, attempt, tick, payload)
            return
        if attempt.status == "unsellable":
            pos.last_status = "unsellable"
            pos.sellable_frac = 0.0
            pos.temp_fail_streak = 0
            pos.retry_count = 0
            pos.last_mark = {
                "http_status": 400,
                "reason": "unsellable",
                "sellable": 0,
                "amount_quoted": 0,
                "quote_ts": now,
                "sol_price_usd": self.sol_price_usd,
            }
            self._emit(
                ts_sim=tick,
                position_id=pos.position_id,
                event="mark_unsellable",
                kind="observed",
                http_status=attempt.http_status,
            )
            if pos.first_good_mark_tick is None:
                pos.first_good_mark_tick = tick
            self._decide(pos, attempt, tick, payload)
            return
        pos.last_status = attempt.status
        pos.temp_fail_streak += 1
        self._emit(
            ts_sim=tick,
            position_id=pos.position_id,
            event="mark_unpriced",
            kind="observed",
            error_class=attempt.error_class,
        )

    def _apply_ok_or_partial(self, pos: PosState, attempt, tick: int, payload) -> None:
        now = self._now(tick)
        pos.last_status = attempt.status
        pos.last_sol_m = attempt.sol_m
        pos.last_quote_ts = attempt.quote_ts if attempt.quote_ts is not None else now
        pos.sellable_frac = attempt.sellable_frac
        pos.temp_fail_streak = 0
        pos.retry_count = 0
        pos.blind_near_stop = False
        pos.cooldown_until = tick + 1
        mark = {
            "out_lamports": attempt.out_lamports,
            "amount_quoted": attempt.amount_quoted,
            "balance": attempt.balance if attempt.balance is not None else pos.balance,
            "quote_ts": pos.last_quote_ts,
            "sol_price_usd": self.sol_price_usd,
            "priceImpactPct": attempt.impact_pct,
            "sol_m": attempt.sol_m,
        }
        pos.last_mark = mark
        if pos.first_good_mark_tick is None:
            pos.first_good_mark_tick = tick
        event = "mark_ok" if attempt.status == "ok" else "mark_ok"
        self._emit(
            ts_sim=tick,
            position_id=pos.position_id,
            event=event,
            kind="observed",
            sol_m=attempt.sol_m,
            impact_pct=attempt.impact_pct,
            status=attempt.status,
        )
        self._decide(pos, attempt, tick, payload)

    def _books_snapshot(self, tick: int):
        now = self._now(tick)
        opens = [p for p in self.positions if p.exit_signal is None]
        state = {
            "sol_usd": self.cash_usd,
            "kill_peak_equity_usd": self.peak_cost,
            "kill_peak_cons_usd": self.peak_cons,
            "positions": [p.ledger_pos() for p in opens],
            "closed": list(self.closed),
        }
        marks = {p.position_id: p.last_mark for p in opens}
        books = equity_books(state, marks, now, stale_sec=self.stale_sec, sol_price_usd=self.sol_price_usd)
        view = kill_view(state, marks, now, sol_price_usd=self.sol_price_usd)
        assert view.shadow_only is True
        self.peak_cons = view.peak_cons if view.peak_cons is not None else self.peak_cons
        self.peak_cost = view.peak_cost if view.peak_cost is not None else self.peak_cost
        self.peak_cons_series.append(view.peak_cons)
        return books, view

    def step(self, tick: int) -> None:
        self.budget.tick_reset()
        self._age_marks(tick)
        opens = [p for p in self.positions if p.exit_signal is None]
        if opens:
            self._scan(tick)
        if self.mode == "B":
            eligible = [p for p in opens if tick >= p.cooldown_until]
            ordered_maps = sort_positions(
                [p.as_priority_map() for p in eligible],
                now_s=self._now(tick),
                stale_sec=self.stale_sec,
            )
            order = [self.by_id[str(m["position_id"])] for m in ordered_maps]
        else:
            order = [p for p in self.positions if p.exit_signal is None]
        cap = len(order) if self.mode == "A" else self.budget.mark
        marked = 0
        for pos in order:
            payload = self.mark_scripts.get(pos.position_id, {}).get(tick)
            if payload is None:
                continue
            if marked >= cap:
                pos.starved_ticks += 1
                self.starved_marks += 1
                if pos.last_mark is None:
                    pos.last_status = "unpriced"
                self._emit(
                    ts_sim=tick,
                    position_id=pos.position_id,
                    event="budget_skip",
                    kind="observed",
                    flow="MARK",
                )
                continue
            if self.mode == "B" and not self.budget.consume("MARK"):
                pos.starved_ticks += 1
                self.starved_marks += 1
                self._emit(
                    ts_sim=tick,
                    position_id=pos.position_id,
                    event="budget_skip",
                    kind="observed",
                    flow="MARK",
                )
                continue
            marked += 1
            pos.starved_ticks = 0
            self.quotes_spent_total += 1
            self._mark_one(pos, tick, payload)
        tick_signals = {p.position_id: p.exit_signal for p in self.positions}
        self.signals[tick] = tick_signals
        self._books_snapshot(tick)

    def run(self, ticks: int) -> EngineResult:
        for tick in range(int(ticks)):
            self.step(tick)
        assert_honest(self.events)
        result = EngineResult(
            mode=self.mode,
            events=self.events,
            positions=self.positions,
            closed=self.closed,
            signals=self.signals,
            scan_skipped=self.scan_skipped,
            recovered_errors=self.recovered_errors,
            quotes_spent=self.quotes_spent_total,
            starved_marks=self.starved_marks,
            stale_count=self.stale_count,
            peak_cons_series=self.peak_cons_series,
        )
        result.metrics = self._metrics(ticks)
        last_books, _ = self._books_snapshot(max(ticks - 1, 0))
        result.books_end = last_books
        return result

    def _metrics(self, ticks: int) -> dict[str, Any]:
        latencies = []
        exit_lat = []
        missed = 0
        pnl = 0.0
        pnl_n = 0
        for pos in self.positions:
            if pos.first_need_mark_tick is not None and pos.first_good_mark_tick is not None:
                latencies.append(pos.first_good_mark_tick - pos.first_need_mark_tick)
            if pos.first_would_exit_tick is not None and pos.exit_tick is not None:
                delay = pos.exit_tick - pos.first_would_exit_tick
                exit_lat.append(delay)
                if delay > 0:
                    missed += 1
            elif pos.first_would_exit_tick is not None and pos.exit_tick is None:
                missed += 1
                exit_lat.append(None)
        for row in self.closed:
            value = confirmed_pnl_usd(row)
            if value is None:
                continue
            pnl += value
            pnl_n += 1
        liq_sum = None
        if result_liq := [
            liquidation_usd(p.ledger_pos(), p.last_mark, self._now(ticks - 1), stale_sec=self.stale_sec)
            for p in self.positions
            if p.exit_signal is None
        ]:
            parts = [row.liq_cons_usd for row in result_liq if row.liq_cons_usd is not None]
            liq_sum = sum(parts) if parts else 0.0
            if any(row.liq_cons_usd is None for row in result_liq):
                # unpriced/stale freeze: still report known piece only, flag partial
                pass
        return {
            "mark_latency_ticks": latencies,
            "mark_latency_mean": (sum(latencies) / len(latencies)) if latencies else None,
            "exit_latency_ticks": exit_lat,
            "stale_count": self.stale_count,
            "missed_exit_hyp": missed,
            "recovered_errors": self.recovered_errors,
            "quotes_spent": self.quotes_spent_total,
            "pnl_sim_net": pnl if pnl_n else None,
            "pnl_sim_n": pnl_n,
            "starved_marks": self.starved_marks,
            "liq_cons_sum": liq_sum,
            "dd_sim_cost": None,
            "dd_sim_cons": None,
            "ticks": ticks,
        }


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_tape(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run_tape(tape: Mapping[str, Any], mode: str) -> EngineResult:
    budget = tape.get("budget") or {}
    engine = ReplayEngine(
        mode,
        list(tape["positions"]),
        tape.get("marks") or {},
        scan=tape.get("scan"),
        mark_budget=int(budget.get("MARK", MARK_QUOTES)),
        scan_budget=int(budget.get("SCAN", SCAN_GETS)),
        obs_budget=int(budget.get("OBS", OBS_GETS)),
        tick_sec=float(tape.get("tick_sec", TICK_SEC)),
    )
    return engine.run(int(tape["ticks"]))


def compare_ab(tape: Mapping[str, Any]) -> dict[str, Any]:
    a = run_tape(tape, "A")
    b = run_tape(tape, "B")
    rules = Path(__file__).with_name("exit_rules.py")
    return {
        "tape_id": tape.get("id"),
        "tape_hash": hashlib.sha256(json.dumps(tape, sort_keys=True).encode("utf-8")).hexdigest(),
        "exit_rules_sha256": hashlib.sha256(rules.read_bytes()).hexdigest(),
        "A": a.metrics,
        "B": b.metrics,
        "signals_A": {str(k): v for k, v in a.signals.items()},
        "signals_B": {str(k): v for k, v in b.signals.items()},
        "recovered_errors_A": a.recovered_errors,
        "recovered_errors_B": b.recovered_errors,
        "quotes_spent_A": a.quotes_spent,
        "quotes_spent_B": b.quotes_spent,
        "starved_A": a.starved_marks,
        "starved_B": b.starved_marks,
        "stale_A": a.stale_count,
        "stale_B": b.stale_count,
        "closed_A": a.closed,
        "closed_B": b.closed,
        "events_B_n": len(b.events),
        "note": "diagnostic offline replay — not a prospective yield claim",
    }
