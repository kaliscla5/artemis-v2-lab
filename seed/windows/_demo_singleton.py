"""Singleton lock for demo / UI — prevents orphan main.py rate-limit swarm."""

from __future__ import annotations

import atexit
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK_DIR = ROOT / "logs"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            import ctypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
            )
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            return False
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire(name: str, *, stale_sec: float = 86400.0) -> Path:
    """Write logs/{name}.pid ; raise SystemExit if another live instance holds it."""
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    path = LOCK_DIR / f"{name}.pid"
    if path.is_file():
        try:
            old = int((path.read_text(encoding="utf-8") or "0").strip().split()[0])
        except (ValueError, OSError):
            old = 0
        if old and old != os.getpid() and _pid_alive(old):
            # Allow replace only if lock file is absurdly stale AND process check
            # somehow lied; otherwise refuse second instance.
            try:
                age = time.time() - path.stat().st_mtime
            except OSError:
                age = 0.0
            if age < float(stale_sec):
                print(
                    f"Singleton {name}: déjà actif pid={old}. "
                    f"Stoppez-le avant de relancer.",
                    flush=True,
                )
                raise SystemExit(75)
        try:
            path.unlink()
        except OSError:
            pass
    path.write_text(f"{os.getpid()}\n", encoding="utf-8")

    def _clear() -> None:
        try:
            if path.is_file():
                cur = int((path.read_text(encoding="utf-8") or "0").strip().split()[0])
                if cur == os.getpid():
                    path.unlink()
        except OSError:
            pass

    atexit.register(_clear)
    return path
