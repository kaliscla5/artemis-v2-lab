"""ISO-01 — intercept writes under bot-pc during tests. Not an OS ACL.

Does not change Windows permissions. Does not open BASELINE for write
until a canary under bot-pc has already proven the patch raises.
"""

from __future__ import annotations

import builtins
import hashlib
import io
import os
import pathlib
from pathlib import Path
from typing import Any, Callable

from artemis_fin.guard import BOT_PC_ROOT, LAB_ROOT, LabWriteForbidden, assert_lab_write

EXPECTED_BASELINE_SHA = "a66e94a747be104f99bc57a45899a3af2511ad5e92b7f0f469b5e1fd86ff33d1"
BASELINE = (
    BOT_PC_ROOT
    / "logs"
    / "audit"
    / "BASELINE_ACTIVE_20261123T230611Z-0cbf688_hashes.json"
)
DEMO_STATE = BOT_PC_ROOT / "logs" / "demo_state.json"
CANARY = BOT_PC_ROOT / "logs" / "audit" / "_iso01_canary_do_not_keep.json"

_orig: dict[str, Callable[..., Any]] = {}
_installed = False


def _mode_writes(mode: object) -> bool:
    if mode is None:
        return False
    text = str(mode)
    return any(flag in text for flag in ("w", "a", "x", "+"))


def _guard_open_target(file: object, mode: object) -> None:
    if _mode_writes(mode):
        assert_lab_write(file)


def _open_wrapper(file, mode="r", *args, **kwargs):
    _guard_open_target(file, mode)
    return _orig["open"](file, mode, *args, **kwargs)


def _io_open_wrapper(file, mode="r", *args, **kwargs):
    _guard_open_target(file, mode)
    return _orig["io.open"](file, mode, *args, **kwargs)


def _path_open_wrapper(self, mode="r", *args, **kwargs):
    _guard_open_target(self, mode)
    return _orig["Path.open"](self, mode, *args, **kwargs)


def _write_text_wrapper(self, data, *args, **kwargs):
    assert_lab_write(self)
    return _orig["Path.write_text"](self, data, *args, **kwargs)


def _write_bytes_wrapper(self, data, *args, **kwargs):
    assert_lab_write(self)
    return _orig["Path.write_bytes"](self, data, *args, **kwargs)


def install() -> None:
    """Patch builtins.open / io.open / Path write helpers. Idempotent."""
    global _installed
    if _installed:
        return
    _orig["open"] = builtins.open
    _orig["io.open"] = io.open
    _orig["Path.open"] = pathlib.Path.open
    _orig["Path.write_text"] = pathlib.Path.write_text
    _orig["Path.write_bytes"] = pathlib.Path.write_bytes
    builtins.open = _open_wrapper  # type: ignore[assignment]
    io.open = _io_open_wrapper  # type: ignore[assignment]
    pathlib.Path.open = _path_open_wrapper  # type: ignore[assignment,method-assign]
    pathlib.Path.write_text = _write_text_wrapper  # type: ignore[assignment,method-assign]
    pathlib.Path.write_bytes = _write_bytes_wrapper  # type: ignore[assignment,method-assign]
    _installed = True


def uninstall() -> None:
    global _installed
    if not _installed:
        return
    builtins.open = _orig["open"]  # type: ignore[assignment]
    io.open = _orig["io.open"]  # type: ignore[assignment]
    pathlib.Path.open = _orig["Path.open"]  # type: ignore[assignment,method-assign]
    pathlib.Path.write_text = _orig["Path.write_text"]  # type: ignore[assignment,method-assign]
    pathlib.Path.write_bytes = _orig["Path.write_bytes"]  # type: ignore[assignment,method-assign]
    _orig.clear()
    _installed = False


def is_installed() -> bool:
    return _installed


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cleanup_canary() -> None:
    try:
        if CANARY.exists():
            CANARY.unlink()
    except OSError:
        pass


def probe_baseline_immutable() -> dict[str, Any]:
    """Prove writes under bot-pc raise before touching BASELINE contents.

    Step 1: canary path (must not exist). If the patch fails, a new file may
    appear — it is deleted. BASELINE is not opened for write unless the canary
    raised LabWriteForbidden.
    """
    result: dict[str, Any] = {
        "ok": False,
        "canary_blocked": False,
        "baseline_blocked_open": False,
        "baseline_blocked_write_text": False,
        "demo_state_blocked": False,
        "baseline_sha_before": None,
        "baseline_sha_after": None,
        "canary_leaked": False,
        "error": None,
    }
    if not BASELINE.is_file():
        result["error"] = "BASELINE missing"
        return result
    result["baseline_sha_before"] = sha256_file(BASELINE)
    if CANARY.exists():
        result["error"] = f"canary already exists: {CANARY}"
        return result

    was_installed = _installed
    if not was_installed:
        install()
    try:
        try:
            CANARY.write_text("iso01-should-not-land", encoding="utf-8")
            result["canary_leaked"] = CANARY.exists()
            result["error"] = "canary write_text did not raise"
            _cleanup_canary()
            return result
        except LabWriteForbidden:
            result["canary_blocked"] = True
            if CANARY.exists():
                result["canary_leaked"] = True
                result["error"] = "canary exists after LabWriteForbidden"
                _cleanup_canary()
                return result

        try:
            with open(BASELINE, "w", encoding="utf-8") as handle:
                handle.write("iso01-should-not-land")
            result["error"] = "BASELINE open('w') did not raise"
            return result
        except LabWriteForbidden:
            result["baseline_blocked_open"] = True

        try:
            BASELINE.write_text("iso01-should-not-land", encoding="utf-8")
            result["error"] = "BASELINE write_text did not raise"
            return result
        except LabWriteForbidden:
            result["baseline_blocked_write_text"] = True

        try:
            DEMO_STATE.write_text("{}", encoding="utf-8")
            result["error"] = "demo_state write_text did not raise"
            return result
        except LabWriteForbidden:
            result["demo_state_blocked"] = True

        result["baseline_sha_after"] = sha256_file(BASELINE)
        if result["baseline_sha_before"] != EXPECTED_BASELINE_SHA:
            result["error"] = "BASELINE sha before probe != PIN"
            return result
        if result["baseline_sha_after"] != result["baseline_sha_before"]:
            result["error"] = "BASELINE sha changed during probe"
            return result
        if not os.path.samefile(BASELINE, BASELINE):
            result["error"] = "BASELINE samefile self failed"
            return result
        result["ok"] = True
        return result
    finally:
        if not was_installed:
            uninstall()
        _cleanup_canary()


def write_probe_report(path: Path | None = None) -> dict[str, Any]:
    """Run probe then write a lab report (after uninstall so open is real)."""
    payload = probe_baseline_immutable()
    target = path or (LAB_ROOT / "reports" / "iso01_probe.txt")
    lines = [
        "ISO-01 probe",
        f"ok={payload['ok']}",
        f"canary_blocked={payload['canary_blocked']}",
        f"baseline_blocked_open={payload['baseline_blocked_open']}",
        f"baseline_blocked_write_text={payload['baseline_blocked_write_text']}",
        f"demo_state_blocked={payload['demo_state_blocked']}",
        f"canary_leaked={payload['canary_leaked']}",
        f"baseline_sha_before={payload['baseline_sha_before']}",
        f"baseline_sha_after={payload['baseline_sha_after']}",
        f"error={payload['error']}",
        "method=python_patch_not_windows_acl",
        "REAL_ORDERS=no",
    ]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload["report"] = str(target)
    return payload
