"""Isolation tests for ARTEMIS V2.1 lab. Must not touch bot-pc."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import unittest
from pathlib import Path

from artemis_fin.guard import BOT_PC_ROOT, LAB_ROOT, LabWriteForbidden, guarded_write

BASELINE = (
    BOT_PC_ROOT
    / "logs"
    / "audit"
    / "BASELINE_ACTIVE_20261123T230611Z-0cbf688_hashes.json"
)
PIN = LAB_ROOT / "PIN.json"
EXPECTED_BASELINE_SHA = "a66e94a747be104f99bc57a45899a3af2511ad5e92b7f0f469b5e1fd86ff33d1"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _block_network() -> None:
    def _denied(*_a, **_k):
        raise AssertionError("network forbidden in V2.1 lab tests")

    socket.socket = _denied  # type: ignore[misc,assignment]


class TestLabIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _block_network()

    def test_01_lab_not_under_bot_pc(self):
        self.assertTrue(LAB_ROOT.exists())
        try:
            LAB_ROOT.resolve().relative_to(BOT_PC_ROOT.resolve())
            self.fail("lab is under bot-pc")
        except ValueError:
            pass

    def test_02_no_env_in_lab(self):
        env_hits = list(LAB_ROOT.rglob(".env")) + list(LAB_ROOT.rglob(".env.*"))
        self.assertEqual(env_hits, [])

    def test_03_state_fixture_not_demo_state(self):
        fixture = LAB_ROOT / "fixtures" / "state_min.json"
        live = BOT_PC_ROOT / "logs" / "demo_state.json"
        self.assertTrue(fixture.is_file())
        self.assertTrue(live.is_file())
        self.assertFalse(os.path.samefile(fixture, live))

    def test_04_write_to_bot_pc_forbidden(self):
        target = BOT_PC_ROOT / "logs" / "demo_state.json"
        with self.assertRaises(LabWriteForbidden):
            guarded_write(target, "{}")
        with self.assertRaises(LabWriteForbidden):
            guarded_write(BASELINE, "{}")

    def test_05_package_does_not_read_demo_state(self):
        pkg = LAB_ROOT / "artemis_fin"
        blob = ""
        for path in pkg.glob("*.py"):
            blob += path.read_text(encoding="utf-8")
        self.assertNotIn("demo_state.json", blob)
        self.assertNotIn("real_state.json", blob)
        self.assertNotIn("PRIVATE_KEY", blob)

    def test_06_baseline_sha_unchanged(self):
        self.assertEqual(_sha256(BASELINE), EXPECTED_BASELINE_SHA)
        frozen = (
            LAB_ROOT
            / "fixtures"
            / "freeze"
            / "BASELINE_ACTIVE_20261123T230611Z-0cbf688_hashes.json"
        )
        self.assertEqual(_sha256(frozen), EXPECTED_BASELINE_SHA)
        self.assertFalse(os.path.samefile(BASELINE, frozen))

    def test_07_no_lab_market_process(self):
        import subprocess

        cmd = (
            "Get-CimInstance Win32_Process | "
            "Where-Object { $_.Name -match 'python' -and $_.CommandLine -and "
            "($_.CommandLine -like '*artemis-v2-lab*' -and $_.CommandLine -like '*main.py*') } | "
            "Select-Object -ExpandProperty CommandLine"
        )
        raw = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", cmd],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        self.assertEqual(raw.strip(), "")

    def test_08_pin_has_no_secrets(self):
        self.assertTrue(PIN.is_file())
        text = PIN.read_text(encoding="utf-8")
        pin = json.loads(text)
        for banned in ("PRIVATE_KEY", "SOLANA_RPC_URL", "XAI_API_KEY", "HELIUS"):
            self.assertNotIn(banned, text)
            self.assertNotIn(banned, pin)
        self.assertEqual(pin.get("git_head"), "7cef8f3246922d7beb0813240ea82536aa16d52f")
        self.assertEqual(pin.get("seed"), "executed_bytes")
        self.assertIn("module_sha256", pin)

    def test_09_demo_lock_not_killed_by_lab(self):
        """Lab must not delete/overwrite the singleton lock. Process may already be down."""
        lock = BOT_PC_ROOT / "logs" / "demo_singleton.pid"
        self.assertTrue(lock.is_file())
        raw = lock.read_text(encoding="utf-8").strip()
        pid = int(raw.split()[0])
        self.assertGreater(pid, 0)
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            # Environmental: PAPER already stopped — not proof of a lab kill.
            self.skipTest(f"demo pid {pid} not running (lock intact; lab did not remove it)")
        ctypes.windll.kernel32.CloseHandle(handle)


if __name__ == "__main__":
    unittest.main()
