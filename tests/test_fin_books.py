"""Deterministic V2.1 book / kill / provenance / tracker tests. No network."""

from __future__ import annotations

import json
import socket
import tempfile
import unittest
from pathlib import Path

from artemis_fin.books import (
    STALE_SEC,
    classify_quote,
    confirmed_pnl_usd,
    equity_books,
    liquidation_usd,
    pnl_proxy_usd,
    quote_is_missing_route,
)
from artemis_fin.kill_shadow import KillThresholds, kill_view
from artemis_fin.provenance import MissingProvenance, stamp_trade
from artemis_fin.tracker_forward import append_fill, trade_key

LAB = Path(r"E:\artémis\artemis-v2-lab")
FIXTURES = LAB / "fixtures"
NOW = 1000.0
THR = KillThresholds(daily_loss_usd=120.0, session_dd_usd=120.0, loss_streak=6)


class FakeHTTPError(Exception):
    def __init__(self, status: int, text: str = ""):
        self.response = type("Response", (), {"status_code": status})()
        super().__init__(text or str(status))


def _block_network() -> None:
    def _denied(*_a, **_k):
        raise AssertionError("network forbidden in V2.1 lab tests")

    socket.socket = _denied  # type: ignore[misc,assignment]


def _pos(**extra):
    base = {
        "position_id": "p1",
        "symbol": "SYNTH",
        "mint": "MintSynth1111111111111111111111111111111",
        "size_usd": 10.0,
        "cost_lamports": 1_000_000_000,
        "token_amount_raw": 1000,
    }
    base.update(extra)
    return base


def _state(positions=None, closed=None, **extra):
    st = {
        "sol_usd": 465.53,
        "kill_peak_equity_usd": 524.75,
        "kill_peak_cons_usd": 524.75,
        "positions": positions if positions is not None else [_pos()],
        "closed": closed or [],
    }
    st.update(extra)
    return st


def _load_json(name: str) -> dict:
    return json.loads((FIXTURES / "quotes" / name).read_text(encoding="utf-8"))


def _combo_fills() -> list[dict]:
    rows = []
    for line in (FIXTURES / "combo" / "fills.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            row["closed_at"] = row["ts"]
            row["symbol"] = row["sym"]
            row["sol_multiple"] = row["sol_m"]
            rows.append(row)
    return rows


class TestQuoteClassification(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _block_network()

    def test_429_is_not_missing_route(self):
        err = FakeHTTPError(429, "429 Too Many Requests")
        self.assertFalse(quote_is_missing_route(err))
        self.assertEqual(classify_quote({"error": err}, NOW), "unpriced")
        self.assertEqual(classify_quote(_load_json("http429.json"), NOW), "unpriced")

    def test_http_400_is_missing_route(self):
        err = FakeHTTPError(400, "no route")
        self.assertTrue(quote_is_missing_route(err))
        self.assertEqual(classify_quote({"error": err}, NOW), "unsellable")


class TestConfirmedPnL(unittest.TestCase):
    def test_winning_trade(self):
        row = {
            "cost_lamports": 1_000_000_000,
            "out_lamports": 1_200_000_000,
            "size_usd": 10,
            "sol_multiple": 1.2,
        }
        self.assertEqual(confirmed_pnl_usd(row), 2.0)
        self.assertAlmostEqual(pnl_proxy_usd(row), 2.0)

    def test_losing_trade(self):
        row = {
            "cost_lamports": 1_000_000_000,
            "out_lamports": 800_000_000,
            "size_usd": 10,
            "sol_multiple": 0.8,
        }
        self.assertEqual(confirmed_pnl_usd(row), -2.0)
        self.assertAlmostEqual(pnl_proxy_usd(row), -2.0)

    def test_zero_multiple_without_out_is_unknown(self):
        self.assertIsNone(
            confirmed_pnl_usd({"sol_multiple": 0.0, "size_usd": 22})
        )
        self.assertEqual(pnl_proxy_usd({"sol_multiple": 0.0, "size_usd": 22}), -22.0)


class TestLiquidationCases(unittest.TestCase):
    def test_unsellable_open_has_no_confirmed_pnl(self):
        pos = _pos()
        mark = _load_json("missing_route.json")
        liq = liquidation_usd(pos, mark, NOW)
        self.assertEqual(liq.status, "unsellable")
        self.assertEqual(liq.liq_cons_usd, 0.0)
        self.assertIsNone(confirmed_pnl_usd(pos))
        books = equity_books(_state(positions=[pos]), {"p1": mark}, NOW)
        self.assertEqual(books.statuses["p1"], "unsellable")
        self.assertEqual(books.unsellable_cost_usd, 10.0)

    def test_missing_mark_is_unpriced(self):
        pos = _pos()
        books = equity_books(_state(positions=[pos]), {}, NOW)
        self.assertEqual(books.statuses["p1"], "unpriced")
        self.assertTrue(books.equity_cons_partial)
        self.assertIsNone(books.liquidations[0].latent_usd)
        view0 = kill_view(_state(positions=[pos], kill_peak_cons_usd=400.0), {}, NOW, THR)
        view1 = kill_view(_state(positions=[pos], kill_peak_cons_usd=400.0), {}, NOW + 5, THR)
        self.assertEqual(view0.peak_cons, 400.0)
        self.assertEqual(view1.peak_cons, 400.0)

    def test_http_429_does_not_confirm_loss(self):
        pos = _pos()
        mark = _load_json("http429.json")
        closed = [
            {
                "closed_at": NOW - 10,
                "cost_lamports": 1_000_000_000,
                "out_lamports": 1_000_000_000,
                "size_usd": 10,
                "sol_multiple": 1.0,
            }
        ]
        state = _state(positions=[pos], closed=closed)
        view = kill_view(state, {"p1": mark}, NOW, THR)
        self.assertEqual(view.unpriced_n, 1)
        self.assertEqual(view.unsellable_n, 0)
        self.assertIsNone(view.tripped_cons)
        self.assertEqual(view.daily_confirmed, 0.0)
        self.assertIsNone(confirmed_pnl_usd(pos))

    def test_stale_quote_not_used_as_fresh_liq(self):
        pos = _pos()
        mark = dict(_load_json("ok.json"))
        mark["quote_ts"] = NOW - STALE_SEC - 1
        liq = liquidation_usd(pos, mark, NOW)
        self.assertEqual(liq.status, "stale")
        self.assertIsNone(liq.liq_quoted_usd)
        self.assertIsNone(liq.liq_cons_usd)
        view = kill_view(
            _state(positions=[pos], kill_peak_cons_usd=400.0),
            {"p1": mark},
            NOW,
            THR,
        )
        self.assertEqual(view.stale_n, 1)
        self.assertEqual(view.peak_cons, 400.0)

    def test_partial_route_no_scale_in_cons(self):
        pos = _pos()
        mark = _load_json("partial.json")
        liq = liquidation_usd(pos, mark, NOW)
        self.assertEqual(liq.status, "partial")
        self.assertAlmostEqual(liq.liq_quoted_usd, 2.0)
        self.assertAlmostEqual(liq.liq_cons_usd, 2.0)
        self.assertAlmostEqual(liq.liq_scaled_est_usd, 5.0)
        self.assertIn("partial_route", liq.flags)
        books = equity_books(_state(positions=[pos]), {"p1": mark}, NOW)
        self.assertAlmostEqual(books.equity_cons, 465.53 + 2.0)
        self.assertNotAlmostEqual(books.equity_cons, 465.53 + 5.0)

    def test_fee_present_slippage_unknown(self):
        pos = _pos()
        mark = _load_json("fee.json")
        liq = liquidation_usd(pos, mark, NOW)
        self.assertAlmostEqual(liq.fee_usd, 1.0)
        self.assertIsNone(liq.slippage_usd)

    def test_multiple_positions_isolated(self):
        ok_mark = _load_json("ok.json")
        dead = _load_json("missing_route.json")
        positions = [
            _pos(position_id="win"),
            _pos(position_id="dead", symbol="DEAD", mint="MintDead"),
            _pos(position_id="blank", symbol="BLANK", mint="MintBlank"),
        ]
        marks = {"win": ok_mark, "dead": dead}
        books = equity_books(_state(positions=positions), marks, NOW)
        self.assertEqual(books.statuses["win"], "ok")
        self.assertEqual(books.statuses["dead"], "unsellable")
        self.assertEqual(books.statuses["blank"], "unpriced")
        win = next(x for x in books.liquidations if x.position_id == "win")
        dead_row = next(x for x in books.liquidations if x.position_id == "dead")
        self.assertGreater(win.liq_cons_usd, 0)
        self.assertEqual(dead_row.liq_cons_usd, 0.0)
        self.assertEqual(books.unpriced_cost_usd, 10.0)
        self.assertEqual(books.unsellable_cost_usd, 10.0)


class TestDrawdownAndRestart(unittest.TestCase):
    def test_cost_vs_cons_drawdown(self):
        pos = _pos()
        mark = {
            "out_lamports": 500_000_000,
            "amount_quoted": 1000,
            "balance": 1000,
            "quote_ts": NOW,
            "sol_price_usd": 10.0,
        }
        state = _state(positions=[pos])
        view = kill_view(state, {"p1": mark}, NOW, THR)
        self.assertAlmostEqual(view.equity_cost, 475.53)
        self.assertAlmostEqual(view.dd_cost, 49.22)
        self.assertAlmostEqual(view.equity_cons, 470.53)
        self.assertAlmostEqual(view.dd_cons, 54.22)
        self.assertLess(view.dd_cons, 120.0)
        self.assertFalse(view.tripped_cost)
        self.assertIs(view.shadow_only, True)

    def test_restart_429_does_not_move_peaks(self):
        pos = _pos()
        ok = {
            "out_lamports": 500_000_000,
            "amount_quoted": 1000,
            "balance": 1000,
            "quote_ts": NOW,
            "sol_price_usd": 10.0,
        }
        state = _state(positions=[pos], kill_peak_equity_usd=400.0, kill_peak_cons_usd=400.0)
        first = kill_view(state, {"p1": ok}, NOW, THR)
        self.assertGreater(first.peak_cost, 400.0)
        self.assertGreater(first.peak_cons, 400.0)
        state2 = dict(state)
        state2["kill_peak_equity_usd"] = first.peak_cost
        state2["kill_peak_cons_usd"] = first.peak_cons
        second = kill_view(state2, {"p1": _load_json("http429.json")}, NOW + 1, THR)
        self.assertEqual(second.peak_cost, first.peak_cost)
        self.assertEqual(second.peak_cons, first.peak_cons)
        self.assertEqual(second.daily_confirmed, first.daily_confirmed)
        self.assertIsNone(second.tripped_cons)

    def test_unsellable_lowers_cons_equity_without_confirmed_pnl(self):
        pos = _pos()
        state = _state(positions=[pos])
        view = kill_view(state, {"p1": _load_json("missing_route.json")}, NOW, THR)
        self.assertEqual(view.unsellable_n, 1)
        self.assertAlmostEqual(view.equity_cons, 465.53)
        self.assertAlmostEqual(view.equity_cost, 475.53)
        self.assertIsNone(confirmed_pnl_usd(pos))
        self.assertIs(view.shadow_only, True)


class TestAccountingGap(unittest.TestCase):
    def test_gap_not_rewritten(self):
        closed = [
            {
                "closed_at": NOW - 1,
                "cost_lamports": 1_000_000_000,
                "out_lamports": 0,
                "size_usd": 21.78,
                "sol_multiple": 0.0,
            }
        ]
        books = equity_books(
            _state(positions=[_pos()], closed=closed),
            {},
            NOW,
            bankroll_start_usd=500.0,
        )
        self.assertAlmostEqual(books.equity_cost, 475.53)
        self.assertAlmostEqual(books.gap_usd, -2.69)
        self.assertEqual(books.gap_status, "accounting_gap")


class TestProvenance(unittest.TestCase):
    def test_historical_fills_do_not_gain_era(self):
        pin = {
            "git_head": "7cef8f3246922d7beb0813240ea82536aa16d52f",
            "module_sha256": {"real_exec.py": "abc"},
            "era_id": "combo_v1_p1_s28_larmax25k_buys85",
        }
        for row in _combo_fills():
            stamped = stamp_trade(row, pin, historical=True)
            self.assertNotIn("era_id", stamped)

    def test_new_trade_without_era_raises(self):
        pin = {
            "git_head": "7cef8f3246922d7beb0813240ea82536aa16d52f",
            "module_sha256": {"real_exec.py": "abc"},
        }
        with self.assertRaises(MissingProvenance):
            stamp_trade({"symbol": "NEW", "sol_multiple": 1.0}, pin, historical=False)


class TestTrackerForward(unittest.TestCase):
    def test_replay_duplicate_and_era_split(self):
        fills = _combo_fills()
        with tempfile.TemporaryDirectory(dir=str(LAB / "reports")) as tmp:
            path = Path(tmp) / "fills.jsonl"
            seen: set[str] = set()
            written = []
            for row in fills:
                written.append(append_fill(path, seen, row))
            self.assertEqual(len([w for w in written if w]), 9)
            text1 = path.read_text(encoding="utf-8")
            pnls = [json.loads(line)["pnl"] for line in text1.splitlines() if line]
            self.assertEqual(pnls, [r["pnl"] for r in fills])
            for row in fills:
                self.assertIsNone(append_fill(path, seen, row))
            self.assertEqual(path.read_text(encoding="utf-8"), text1)

            tenth = {
                "mint": "MintTenth111111111111111111111111111111",
                "closed_at": 1795559999.0,
                "symbol": "TENTH",
                "sol_multiple": 1.1,
                "size_usd": 22.0,
                "era_id": "combo_v1_p1_s28_larmax25k_buys85",
                "out_lamports": 1_100_000_000,
                "cost_lamports": 1_000_000_000,
                "quote_status": "ok",
            }
            added = append_fill(path, seen, tenth)
            self.assertIsNotNone(added)
            self.assertEqual(added["size_usd"], 22.0)
            self.assertEqual(added["era_id"], "combo_v1_p1_s28_larmax25k_buys85")
            self.assertAlmostEqual(added["pnl_proxy_usd"], 2.2)
            self.assertAlmostEqual(added["pnl_confirmed_usd"], 2.2)
            self.assertIsNone(append_fill(path, seen, tenth))

            other_era = dict(tenth)
            other_era["era_id"] = "combo_v2_lab_only"
            split = append_fill(path, seen, other_era)
            self.assertIsNotNone(split)
            keys = {trade_key(tenth, with_era=True), trade_key(other_era, with_era=True)}
            self.assertEqual(len(keys), 2)
            lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
            self.assertTrue(all("era_id" not in json.loads(x) for x in text1.splitlines() if x))
            self.assertEqual(sum(1 for r in lines if r.get("era_id") == "combo_v2_lab_only"), 1)


if __name__ == "__main__":
    unittest.main()
