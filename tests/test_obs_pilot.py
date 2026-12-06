"""Collector guards. No network."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from artemis_obs.guard import OutputWriteForbidden, assert_output_write, write_text
from artemis_obs.pilot import (
    PilotConfig,
    PilotState,
    _backoff_seconds,
    _quote_interval,
    ingest,
    run_pilot,
    step,
)
from artemis_obs.quote import QuoteStop, label_horizon, parse_quote, token_amount_raw

PKG = Path(__file__).resolve().parents[1] / "artemis_obs"
BANNED = ("bot" + "-pc", ".env", "seed", "PRIVATE", "XAI", "HELIUS", "api_key", "swapTransaction")


class TestObsPilot(unittest.TestCase):
    def test_source_has_no_secret_refs(self):
        blob = "\n".join(path.read_text(encoding="utf-8") for path in PKG.glob("*.py")).lower()
        for word in BANNED:
            self.assertNotIn(word.lower(), blob)

    def test_write_outside_output_refused(self):
        root = Path(__file__).resolve().parents[1] / "observe" / "pilot24"
        with self.assertRaises(OutputWriteForbidden):
            assert_output_write(root.parent / "nope.txt", root)

    def test_write_inside_output_ok(self):
        root = Path(__file__).resolve().parents[1] / "observe" / "_test_out"
        target = root / "ok.txt"
        write_text(target, "ok", root)
        self.assertEqual(target.read_text(encoding="utf-8"), "ok")
        target.unlink()

    def test_429_backs_off_without_consuming_cap(self):
        calls = {"n": 0}
        sleeps: list[float] = []

        def http(_url: str):
            calls["n"] += 1
            if calls["n"] == 1:
                raise QuoteStop(429)
            return 200, {"outAmount": "1000000"}

        clock_box = {"t": 1000.0}

        def clock() -> float:
            return clock_box["t"]

        def sleep(sec: float) -> None:
            sleeps.append(sec)
            clock_box["t"] += sec

        lines = [
            json.dumps(
                {"event": "detect", "mint": "Mint111", "ts": 1000.0, "price_usd": 0.001, "decimals": 6}
            )
        ]
        out = Path(__file__).resolve().parents[1] / "observe" / "_test_429"
        payload = run_pilot(
            PilotConfig(input_path=Path("unused"), output_root=out, hours=24, cap=10, min_gap_sec=0),
            clock=clock,
            http=http,
            sleep=sleep,
            input_lines=lines,
        )
        self.assertEqual(payload["quotes"], 1)
        self.assertNotEqual(payload["stopped"], "http_429")
        self.assertEqual(payload["n_backoffs"], 1)
        self.assertEqual(sleeps[0], 30.0)
        self.assertEqual(calls["n"], 2)

    def test_429_honors_retry_after_and_expo(self):
        self.assertEqual(_backoff_seconds(1, 15.0), 15.0)
        self.assertEqual(_backoff_seconds(1, None), 30.0)
        self.assertEqual(_backoff_seconds(2, None), 60.0)
        self.assertEqual(_backoff_seconds(5, None), 480.0)
        self.assertEqual(_backoff_seconds(8, None), 600.0)
        self.assertEqual(_backoff_seconds(2, 900.0), 600.0)

        calls = {"n": 0}
        sleeps: list[float] = []

        def http(_url: str):
            calls["n"] += 1
            if calls["n"] == 1:
                raise QuoteStop(429, retry_after=15)
            if calls["n"] == 2:
                raise QuoteStop(429)
            return 200, {"outAmount": "1000000"}

        clock_box = {"t": 0.0}

        def clock() -> float:
            return clock_box["t"]

        def sleep(sec: float) -> None:
            sleeps.append(sec)
            clock_box["t"] += sec

        lines = [
            json.dumps({"event": "detect", "mint": "MintRetry", "ts": 0.0, "price_usd": 1.0, "decimals": 0})
        ]
        out = Path(__file__).resolve().parents[1] / "observe" / "_test_429_retry"
        payload = run_pilot(
            PilotConfig(input_path=Path("unused"), output_root=out, hours=24, cap=10, min_gap_sec=0),
            clock=clock,
            http=http,
            sleep=sleep,
            input_lines=lines,
        )
        self.assertEqual(payload["quotes"], 1)
        self.assertEqual(payload["n_backoffs"], 2)
        self.assertEqual(sleeps[:2], [15.0, 60.0])
        self.assertNotEqual(payload["stopped"], "http_429")

    def test_cap_and_labels(self):
        calls = {"n": 0}

        def http(_url: str):
            calls["n"] += 1
            # t0 out 1_000_000 ; later outs 10_000 => collapse
            out = 1_000_000 if calls["n"] == 1 else 10_000
            return 200, {"outAmount": str(out)}

        clock_box = {"t": 0.0}

        def clock() -> float:
            return clock_box["t"]

        lines = [
            json.dumps({"event": "detect", "mint": "Mint222", "ts": 0.0, "price_usd": 1.0, "decimals": 0})
        ]
        out = Path(__file__).resolve().parents[1] / "observe" / "_test_cap"
        state = PilotState(started=0.0)
        ingest(lines, state, 0.0)
        step(state, PilotConfig(input_path=Path("unused"), output_root=out, cap=1, min_gap_sec=0), 0.0, http)
        self.assertEqual(state.stopped, "cap")
        self.assertEqual(state.quotes, 1)
        self.assertEqual(label_horizon(1_000_000, 10_000), "collapse")
        self.assertEqual(label_horizon(1_000_000, 900_000), "survivor")
        self.assertEqual(label_horizon(None, 1), "unpriced")
        self.assertIsNone(token_amount_raw(0, 6))
        with self.assertRaises(QuoteStop):
            parse_quote(429, {})

    def test_package_does_not_open_env(self):
        blob = "\n".join(path.read_text(encoding="utf-8") for path in PKG.glob("*.py"))
        self.assertNotIn("load_dotenv", blob)
        self.assertNotIn("environ", blob)

    def test_quotes_per_hour_interval(self):
        cfg = PilotConfig(input_path=Path("unused"), quotes_per_hour=50.5, min_gap_sec=2.0)
        self.assertAlmostEqual(_quote_interval(cfg), 3600.0 / 50.5)
        cfg_off = PilotConfig(input_path=Path("unused"), quotes_per_hour=0.0, min_gap_sec=2.0)
        self.assertEqual(_quote_interval(cfg_off), 2.0)
        cfg_floor = PilotConfig(input_path=Path("unused"), quotes_per_hour=10_000.0, min_gap_sec=2.0)
        self.assertEqual(_quote_interval(cfg_floor), 2.0)

    def test_admission_and_followup_priority(self):
        def http(_url: str):
            return 200, {"outAmount": "1000000"}

        out = Path(__file__).resolve().parents[1] / "observe" / "_test_pace"
        cfg = PilotConfig(
            input_path=Path("unused"),
            output_root=out,
            cap=6,
            min_gap_sec=0,
            hours=24,
        )
        state = PilotState(started=0.0)
        lines = [
            json.dumps(
                {"event": "detect", "mint": f"Mint{i:03d}", "ts": 0.0, "price_usd": 1.0, "decimals": 0}
            )
            for i in range(5)
        ]
        ingest(lines, state, 0.0)
        self.assertEqual(len(state.jobs), 5)
        for _ in range(10):
            step(state, cfg, 0.0, http)
        self.assertEqual(state.quotes, 2)
        self.assertIsNone(state.stopped)
        started = [slot for slot in state.jobs if slot["out_t0"] is not None]
        self.assertEqual(len(started), 2)
        for _ in range(10):
            step(state, cfg, 15 * 60, http)
        self.assertEqual(state.quotes, 4)
        self.assertTrue(all(slot["out_15"] is not None for slot in started))
        unstarted = [slot for slot in state.jobs if slot["out_t0"] is None]
        self.assertEqual(len(unstarted), 3)
        for _ in range(10):
            step(state, cfg, 60 * 60, http)
        self.assertEqual(state.quotes, 6)
        self.assertEqual(state.stopped, "cap")
        self.assertEqual(len(state.rows), 2)
        self.assertTrue(
            all(row["label_15"] != "unpriced" and row["label_60"] != "unpriced" for row in state.rows)
        )

    def test_run_pilot_rate_limit_does_not_spin(self):
        calls = {"n": 0}

        def http(_url: str):
            calls["n"] += 1
            return 200, {"outAmount": "1000000"}

        lines = [
            json.dumps({"event": "detect", "mint": "MintSpin", "ts": 0.0, "price_usd": 1.0, "decimals": 0})
        ]
        out = Path(__file__).resolve().parents[1] / "observe" / "_test_qph"
        payload = run_pilot(
            PilotConfig(
                input_path=Path("unused"),
                output_root=out,
                hours=1,
                cap=10,
                min_gap_sec=0,
                quotes_per_hour=60.0,
            ),
            clock=lambda: 0.0,
            http=http,
            sleep=lambda _s: None,
            input_lines=lines,
        )
        self.assertEqual(payload["quotes"], 1)
        self.assertEqual(calls["n"], 1)


if __name__ == "__main__":
    unittest.main()
