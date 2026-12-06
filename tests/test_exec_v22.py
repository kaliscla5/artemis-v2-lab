"""ARTEMIS V2.2 execution tests. Fixtures only. Firewall on. No bot-pc writes."""

from __future__ import annotations

import json
import socket
import unittest

from artemis_exec.autopsy import AutopsyHonestyError, assert_honest
from artemis_exec.errors import FakeHTTPError, classify_error
from artemis_exec.exit_rules import HARD_STOP, TAKE_PROFIT, TRAIL_ARM, TRAIL_DROP, decide_exit, should_exit_multiple
from artemis_exec.firewall import (
    BASELINE,
    CANARY,
    DEMO_STATE,
    EXPECTED_BASELINE_SHA,
    install,
    probe_baseline_immutable,
    sha256_file,
)
from artemis_exec.priority import sort_positions, urgency_score
from artemis_exec.replay import ReplayEngine, compare_ab, run_tape
from artemis_exec.resilience import attempt_quote
from artemis_fin.books import confirmed_pnl_usd, quote_is_missing_route
from artemis_fin.guard import LAB_ROOT, LabWriteForbidden
from artemis_fin.kill_shadow import kill_view

FIXTURES = LAB_ROOT / "fixtures" / "exec"
PKG = LAB_ROOT / "artemis_exec"
COST = 1_000_000_000


def _pos(pid="p1", **extra):
    row = {
        "position_id": pid,
        "size_usd": 10.0,
        "cost_lamports": COST,
        "balance": 1000,
        "opened_at": 0,
        "peak_multiple": 1.0,
    }
    row.update(extra)
    return row


def _ok(tick: int, sol_m: float, **extra) -> dict:
    row = {
        "tick": tick,
        "http_status": 200,
        "sol_m": sol_m,
        "out_lamports": int(sol_m * COST),
        "amount_quoted": 1000,
        "balance": 1000,
    }
    row.update(extra)
    return row


def _run(mode: str, positions, marks, ticks, **kwargs) -> object:
    engine = ReplayEngine(mode, positions, marks, **kwargs)
    return engine.run(ticks)


def _events(result, name: str, pid: str | None = None) -> list[dict]:
    out = []
    for row in result.events:
        if row.get("event") != name:
            continue
        if pid is not None and row.get("position_id") != pid:
            continue
        out.append(row)
    return out


def _block_network() -> None:
    def _denied(*_a, **_k):
        raise AssertionError("network forbidden in V2.2 lab tests")

    socket.socket = _denied  # type: ignore[misc,assignment]


class TestIso01(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _block_network()
        install()
        cls.probe = probe_baseline_immutable()
        if not cls.probe["ok"]:
            raise AssertionError(f"ISO-01 probe failed: {cls.probe}")

    def test_I10_write_text_demo_state_forbidden(self):
        before = sha256_file(DEMO_STATE)
        with self.assertRaises(LabWriteForbidden):
            DEMO_STATE.write_text("{}", encoding="utf-8")
        self.assertEqual(sha256_file(DEMO_STATE), before)
        self.assertFalse(CANARY.exists())

    def test_I11_open_baseline_w_forbidden(self):
        before = sha256_file(BASELINE)
        with self.assertRaises(LabWriteForbidden):
            with open(BASELINE, "w", encoding="utf-8") as handle:
                handle.write("no")
        with self.assertRaises(LabWriteForbidden):
            BASELINE.write_text("no", encoding="utf-8")
        self.assertEqual(sha256_file(BASELINE), before)
        self.assertEqual(before, EXPECTED_BASELINE_SHA)

    def test_I12_socket_denied(self):
        with self.assertRaises(AssertionError):
            socket.socket()


class TestExecCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _block_network()
        install()

    def test_E01_rapid_rise_same_profit(self):
        marks = {"p1": [_ok(0, 1.0), _ok(1, 1.4), _ok(2, 2.05)]}
        a = _run("A", [_pos()], marks, 3)
        b = _run("B", [_pos()], marks, 3)
        self.assertEqual(a.positions[0].exit_signal, "profit")
        self.assertEqual(b.positions[0].exit_signal, "profit")
        self.assertEqual(a.positions[0].exit_tick, 2)
        self.assertEqual(b.positions[0].exit_tick, 2)
        self.assertEqual(len(_events(b, "exit_signal", "p1")), 1)

    def test_E02_rapid_fall_stop_no_pnl_before_fill(self):
        marks = {"p1": [_ok(0, 1.0), _ok(1, 0.80), _ok(2, 0.60)]}
        b = _run("B", [_pos()], marks, 3)
        self.assertEqual(b.positions[0].exit_signal, "stop")
        self.assertEqual(b.positions[0].exit_tick, 2)
        fills_before = [e for e in b.events if e["event"] == "fill_sim" and e["ts_sim"] < 2]
        self.assertEqual(fills_before, [])
        fill = _events(b, "fill_sim", "p1")
        self.assertEqual(len(fill), 1)
        self.assertIsNotNone(confirmed_pnl_usd(b.closed[0]))
        unpriced_pnl = confirmed_pnl_usd({"size_usd": 10, "cost_lamports": COST})
        self.assertIsNone(unpriced_pnl)

    def test_E03_rug_unsellable_no_confirmed_pnl(self):
        marks = {
            "p1": [
                _ok(0, 1.2),
                {"tick": 1, "http_status": 400, "reason": "no route", "sellable_frac": 0},
            ]
        }
        b = _run("B", [_pos()], marks, 2)
        self.assertEqual(b.positions[0].last_status, "unsellable")
        self.assertEqual(b.closed, [])
        self.assertIn(b.positions[0].exit_signal, {None, "midhold_unsellable"})
        self.assertIsNone(confirmed_pnl_usd({"size_usd": 10, "cost_lamports": COST, "sol_multiple": 0}))

    def test_E04_jupiter_429_then_stop(self):
        marks = {
            "p1": [
                {"tick": 0, "http_status": 429, "retry_after": 1, "reason": "too many requests"},
                {"tick": 1, "http_status": 429, "retry_after": 1, "reason": "too many requests"},
                _ok(2, 0.60),
            ]
        }
        b = _run("B", [_pos()], marks, 3)
        retries = _events(b, "retry_scheduled", "p1")
        self.assertLessEqual(len(retries), 2)
        self.assertGreaterEqual(len(retries), 1)
        unpriced = _events(b, "mark_unpriced", "p1")
        self.assertTrue(unpriced)
        for row in unpriced:
            self.assertNotEqual(row.get("kind"), "executed")
        self.assertEqual(b.positions[0].exit_signal, "stop")
        self.assertIsNone(confirmed_pnl_usd({"http_status": 429, "size_usd": 10, "cost_lamports": COST}))
        self.assertGreaterEqual(b.recovered_errors, 1)

    def test_E05_gecko_429_does_not_block_mark(self):
        marks = {"p1": [_ok(0, 0.60)]}
        scan = [{"tick": 0, "http_status": 429, "retry_after": 2}]
        b = _run("B", [_pos()], {"p1": marks["p1"]}, 1, scan=scan)
        self.assertGreaterEqual(b.scan_skipped, 1)
        self.assertEqual(b.positions[0].exit_signal, "stop")
        self.assertTrue(_events(b, "mark_ok", "p1") or _events(b, "exit_signal", "p1"))

    def test_E06_timeout_retry_not_unsellable(self):
        marks = {
            "p1": [
                {"tick": 0, "kind": "timeout"},
                _ok(1, 1.0),
            ]
        }
        b = _run("B", [_pos()], marks, 2)
        self.assertNotEqual(b.positions[0].last_status, "unsellable")
        self.assertIsNone(b.positions[0].exit_signal)
        self.assertEqual(b.positions[0].last_status, "ok")

    def test_E07_stale_mark(self):
        marks = {"p1": [_ok(0, 1.1)]}
        b = _run("B", [_pos()], marks, 32)
        self.assertEqual(b.positions[0].last_status, "stale")
        self.assertGreaterEqual(b.stale_count, 1)
        self.assertEqual(b.closed, [])
        self.assertGreaterEqual(len(b.peak_cons_series), 2)
        self.assertEqual(b.peak_cons_series[-1], b.peak_cons_series[1])

    def test_E08_partial_route_no_scale_in_cons(self):
        marks = {
            "p1": [
                {
                    "tick": 0,
                    "http_status": 200,
                    "sol_m": 1.0,
                    "out_lamports": 400000000,
                    "amount_quoted": 400,
                    "balance": 1000,
                    "priceImpactPct": 0.1,
                }
            ]
        }
        b = _run("B", [_pos()], marks, 1)
        self.assertEqual(b.positions[0].last_status, "partial")
        liq = b.books_end.liquidations[0]
        self.assertEqual(liq.status, "partial")
        self.assertIn("partial_route", liq.flags)
        self.assertEqual(liq.liq_cons_usd, liq.liq_quoted_usd)
        scaled_m, _ = should_exit_multiple(1.0, 1.0, HARD_STOP, TRAIL_ARM, TRAIL_DROP, TAKE_PROFIT)
        self.assertIsNone(scaled_m)

    def test_E09_priority_three_positions_budget_2(self):
        positions = [
            _pos("sl", seed_sol_m=0.68, last_sol_m=0.68, opened_at=0),
            _pos("tp", seed_sol_m=1.95, last_sol_m=1.95, opened_at=1),
            _pos("flat", seed_sol_m=1.0, last_sol_m=1.0, opened_at=2),
        ]
        marks = {
            "sl": [_ok(0, 0.68)],
            "tp": [_ok(0, 1.95)],
            "flat": [_ok(0, 1.0)],
        }
        b = _run("B", positions, marks, 1, mark_budget=2)
        skip = _events(b, "budget_skip")
        self.assertEqual(len(skip), 1)
        self.assertEqual(skip[0]["position_id"], "flat")
        ok_ids = [e["position_id"] for e in _events(b, "mark_ok")]
        self.assertEqual(ok_ids[0], "sl")
        self.assertIn("tp", ok_ids)
        self.assertNotIn("flat", ok_ids)
        flat = next(p for p in b.positions if p.position_id == "flat")
        self.assertIsNone(flat.fill)
        self.assertEqual(flat.last_status, "unpriced")

    def test_E10_saturation_ten_opens(self):
        positions = [_pos(f"p{i}", opened_at=i, seed_sol_m=1.0) for i in range(10)]
        marks = {f"p{i}": [_ok(0, 1.0)] for i in range(10)}
        b = _run("B", positions, marks, 1, mark_budget=8)
        self.assertEqual(len(_events(b, "mark_ok")), 8)
        self.assertEqual(len(_events(b, "budget_skip")), 2)
        self.assertEqual(b.starved_marks, 2)
        skipped = {e["position_id"] for e in _events(b, "budget_skip")}
        for pid in skipped:
            pos = next(p for p in b.positions if p.position_id == pid)
            self.assertIsNone(pos.fill)
            self.assertIsNone(confirmed_pnl_usd({"size_usd": pos.size_usd}))

    def test_E11_repeated_429_blind_near_stop(self):
        marks = {
            "p1": [
                {"tick": t, "http_status": 429, "retry_after": 1} for t in range(3)
            ]
        }
        b = _run("B", [_pos(last_sol_m=0.72, seed_sol_m=0.72)], marks, 3)
        self.assertTrue(b.positions[0].blind_near_stop)
        self.assertEqual(b.positions[0].last_status, "unpriced")
        self.assertEqual(b.closed, [])

    def test_E12_unsellable_missing_route(self):
        exc = FakeHTTPError(400, "no route")
        self.assertTrue(quote_is_missing_route(exc))
        classified = classify_error(
            {"http_status": 400, "reason": "no route"},
            now=0.0,
        )
        self.assertEqual(classified.error_class, "missing_route")
        self.assertEqual(classified.quote_status, "unsellable")
        marks = {"p1": [{"tick": 0, "http_status": 400, "reason": "no route"}]}
        b = _run("B", [_pos()], marks, 1)
        self.assertEqual(b.positions[0].last_status, "unsellable")

    def test_E13_trailing_armed_same_reason(self):
        pos = _pos(peak_multiple=1.35)
        marks = {"p1": [_ok(0, 1.05)]}
        a = _run("A", [dict(pos)], marks, 1)
        b = _run("B", [dict(pos)], marks, 1)
        self.assertEqual(a.positions[0].exit_signal, "repli")
        self.assertEqual(b.positions[0].exit_signal, "repli")
        reason, _ = decide_exit(1.05, 1.35)
        self.assertEqual(reason, "repli")

    def test_E14_no_quote_no_invented_stop(self):
        b = _run("B", [_pos()], {"p1": []}, 5)
        self.assertEqual(b.positions[0].last_status, "unpriced")
        self.assertIsNone(b.positions[0].exit_signal)
        self.assertEqual(b.closed, [])

    def test_E15_strategy_preserved_without_stress(self):
        positions = [
            _pos("hold", opened_at=0),
            _pos("late_stop", opened_at=1),
            _pos("rise", opened_at=2),
        ]
        marks = {"hold": [], "late_stop": [], "rise": []}
        for tick in range(20):
            marks["hold"].append(_ok(tick, 1.02))
            sol_stop = 0.60 if tick >= 12 else 1.0
            marks["late_stop"].append(_ok(tick, sol_stop))
            if tick == 0:
                sol_rise = 1.0
            elif tick == 1:
                sol_rise = 1.4
            elif tick >= 5:
                sol_rise = 2.05
            else:
                sol_rise = 1.6
            marks["rise"].append(_ok(tick, sol_rise))
        a = _run("A", [dict(p) for p in positions], marks, 20, mark_budget=8)
        b = _run("B", [dict(p) for p in positions], marks, 20, mark_budget=8)
        for tick in range(20):
            self.assertEqual(a.signals[tick], b.signals[tick], f"E15 diverge at tick {tick}")
        self.assertEqual(a.positions[0].exit_signal, b.positions[0].exit_signal)
        self.assertEqual(a.positions[1].exit_signal, "stop")
        self.assertEqual(b.positions[1].exit_signal, "stop")
        self.assertEqual(a.positions[2].exit_signal, "profit")
        self.assertEqual(b.positions[2].exit_signal, "profit")

    def test_E16_baseline_sha_immutable(self):
        self.assertEqual(sha256_file(BASELINE), EXPECTED_BASELINE_SHA)

    def test_E17_no_real_order_surface(self):
        blob = ""
        for path in PKG.glob("*.py"):
            blob += path.read_text(encoding="utf-8")
        for banned in (
            "swap_tx(",
            "execute_order(",
            "paper_fill(",
            "save_state(",
            "requests.get(",
            "REAL_ORDERS=yes",
        ):
            self.assertNotIn(banned, blob)
        self.assertNotIn("def send(", blob)
        from artemis_fin.kill_shadow import KillView

        view = kill_view(
            {"sol_usd": 465.53, "positions": [], "closed": []},
            {},
            0.0,
        )
        self.assertTrue(view.shadow_only)
        self.assertIsInstance(view, KillView)


class TestAutopsy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        install()
        _block_network()

    def test_A01_e04_retry_then_ok(self):
        marks = {
            "p1": [
                {"tick": 0, "http_status": 429, "retry_after": 1},
                {"tick": 1, "http_status": 429, "retry_after": 1},
                _ok(2, 0.60),
            ]
        }
        b = _run("B", [_pos()], marks, 3)
        self.assertLessEqual(len(_events(b, "retry_scheduled")), 2)
        self.assertTrue(_events(b, "mark_ok", "p1"))
        fills = _events(b, "fill_sim", "p1")
        self.assertEqual(fills[0]["kind"], "executed")
        self.assertIsNotNone(fills[0]["out_lamports"])
        assert_honest(b.events)

    def test_A02_theoretical_as_executed_fails(self):
        bad = [
            {
                "ts_sim": 0,
                "position_id": "p1",
                "event": "mark_ok",
                "kind": "executed",
                "theoretical_px": 1.2,
            }
        ]
        with self.assertRaises(AutopsyHonestyError):
            assert_honest(bad)


class TestReuseAndPriority(unittest.TestCase):
    def test_exit_constants_are_launcher(self):
        self.assertEqual(HARD_STOP, 0.65)
        self.assertEqual(TRAIL_ARM, 1.30)
        self.assertEqual(TRAIL_DROP, 0.22)
        self.assertEqual(TAKE_PROFIT, 2.0)

    def test_urgency_starvation_promotes(self):
        cold = {
            "position_id": "cold",
            "last_status": "ok",
            "last_sol_m": 1.0,
            "peak_multiple": 1.0,
            "size_usd": 10,
            "opened_at": 0,
            "starved_ticks": 8,
            "temp_fail_streak": 0,
        }
        hot = {
            "position_id": "hot",
            "last_status": "ok",
            "last_sol_m": 1.0,
            "peak_multiple": 1.0,
            "size_usd": 10,
            "opened_at": 1,
            "starved_ticks": 0,
            "temp_fail_streak": 0,
        }
        ordered = sort_positions([hot, cold], now_s=0.0)
        self.assertEqual(ordered[0]["position_id"], "cold")
        self.assertGreater(urgency_score(cold, now_s=0.0), urgency_score(hot, now_s=0.0))

    def test_temporary_attempt_has_no_confirmed_pnl(self):
        att = attempt_quote(
            {"http_status": 429, "retry_after": 1},
            now=0.0,
            retry_count=0,
            last_sol_m=0.72,
            last_quote_ts=None,
        )
        self.assertEqual(att.status, "unpriced")
        self.assertIsNone(att.confirmed_pnl)
        self.assertIn("temporary", att.flags)


class TestBenchmarkTapes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        install()
        _block_network()

    def test_tape_cliff_same_stop_latency(self):
        tape = json.loads((FIXTURES / "tape_cliff.json").read_text(encoding="utf-8"))
        cmp = compare_ab(tape)
        self.assertEqual(cmp["signals_A"]["1"]["cliff"], "stop")
        self.assertEqual(cmp["signals_B"]["1"]["cliff"], "stop")
        self.assertEqual(cmp["A"]["exit_latency_ticks"], cmp["B"]["exit_latency_ticks"])

    def test_tape_429_then_rug_no_invented_loss(self):
        tape = json.loads((FIXTURES / "tape_429_then_rug.json").read_text(encoding="utf-8"))
        b = run_tape(tape, "B")
        self.assertEqual(b.closed, [])
        self.assertEqual(b.positions[0].last_status, "unsellable")
        pnl_events = [e for e in b.events if e.get("confirmed_pnl_usd") is not None]
        self.assertEqual(pnl_events, [])

    def test_tape_scan_starve_mark_still_stops(self):
        tape = json.loads((FIXTURES / "tape_scan_starve.json").read_text(encoding="utf-8"))
        b = run_tape(tape, "B")
        self.assertEqual(b.positions[0].exit_signal, "stop")
        self.assertGreaterEqual(b.scan_skipped, 1)

    def test_tape_budget_10_sl_first(self):
        tape = json.loads((FIXTURES / "tape_budget_10.json").read_text(encoding="utf-8"))
        b = run_tape(tape, "B")
        ok = _events(b, "mark_ok")
        self.assertEqual(ok[0]["position_id"], "sl")
        self.assertEqual(len(ok), 8)
        self.assertEqual(b.starved_marks, 2)

    def test_tape_trail_hot_same_repli(self):
        tape = json.loads((FIXTURES / "tape_trail_hot.json").read_text(encoding="utf-8"))
        cmp = compare_ab(tape)
        self.assertEqual(cmp["signals_A"]["0"]["trail"], "repli")
        self.assertEqual(cmp["signals_B"]["0"]["trail"], "repli")


if __name__ == "__main__":
    unittest.main()
