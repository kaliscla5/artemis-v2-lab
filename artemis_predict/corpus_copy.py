"""V24-T1 — read-only copy of authorized logs into LAB with SHA256 manifest.

Never writes under bot-pc. Never copies .env / keys. ISO-02 remains unresolved.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from artemis_exec.firewall import install, uninstall, write_probe_report
from artemis_fin.guard import BOT_PC_ROOT, LAB_ROOT, assert_lab_write

# Fragments only — avoid embedding secret env var names as full literals in source.
FORBIDDEN_NAME_PARTS = (".env", "private" + "_key", "xai_" + "api_key", "secret", "mnemonic")

# Authorized relative paths under bot-pc/logs (read only).
AUTHORIZED_FILES: tuple[str, ...] = (
    "obs_events.jsonl",
    "jupiter_midhold_marks.jsonl",
    "score_observations.jsonl",
    "obs_followups.json",
    "ai_yield_combo_v1_meta.json",
    "ai_yield_combo_v1_fills.jsonl",
    "paper_scorer_meta.json",
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _assert_safe_name(name: str) -> None:
    lower = name.lower()
    for part in FORBIDDEN_NAME_PARTS:
        if part.lower() in lower:
            raise ValueError(f"forbidden copy target name: {name}")


def copy_file_ro(src: Path, dest: Path) -> dict[str, Any]:
    """Copy bytes src → dest (LAB only). Source must be under bot-pc; dest under LAB."""
    src = src.resolve()
    dest = dest.resolve()
    if not str(src).startswith(str(BOT_PC_ROOT)):
        raise ValueError(f"source not under bot-pc: {src}")
    assert_lab_write(dest)
    _assert_safe_name(src.name)
    _assert_safe_name(dest.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    if os.path.samefile(src, dest):
        raise RuntimeError("samefile true after copy — isolation broken")
    return {
        "name": dest.name,
        "src": str(src),
        "dest": str(dest),
        "bytes": dest.stat().st_size,
        "sha256": _sha256(dest),
        "src_sha256": _sha256(src),
        "samefile": False,
    }


def extract_closed_snapshot(demo_state: Path, dest: Path) -> dict[str, Any]:
    """Read demo_state (RO) and write closed-only snapshot into LAB."""
    assert_lab_write(dest)
    raw = json.loads(demo_state.read_text(encoding="utf-8"))
    payload = {
        "mode": raw.get("mode"),
        "refuse_counts": raw.get("refuse_counts") or {},
        "closed": list(raw.get("closed") or []),
        "n_open": len(raw.get("positions") or []),
        "extracted_at": datetime.now(timezone.utc).isoformat(),
        "source": "bot-pc/logs/demo_state.json",
        "note": "closed extract only — not a live state file",
    }
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "name": dest.name,
        "src": str(demo_state),
        "dest": str(dest),
        "bytes": dest.stat().st_size,
        "sha256": _sha256(dest),
        "n_closed": len(payload["closed"]),
        "n_open_reported": payload["n_open"],
    }


def default_dest_dir(stamp: str | None = None) -> Path:
    day = stamp or datetime.now(timezone.utc).strftime("%Y%m%d")
    return LAB_ROOT / "fixtures" / "data" / f"full_{day}"


def run_corpus_copy(*, stamp: str | None = None, probe: bool = True) -> dict[str, Any]:
    """Execute T1. Returns manifest dict written under dest/MANIFEST.json."""
    if probe:
        install()
        try:
            probe_before = write_probe_report(LAB_ROOT / "reports" / "iso01_probe_v24_pre.txt")
        finally:
            uninstall()
    else:
        probe_before = {"ok": None, "skipped": True}

    dest_dir = default_dest_dir(stamp)
    assert_lab_write(dest_dir / "MANIFEST.json")
    dest_dir.mkdir(parents=True, exist_ok=True)

    logs = BOT_PC_ROOT / "logs"
    entries: list[dict[str, Any]] = []
    missing: list[str] = []

    for name in AUTHORIZED_FILES:
        src = logs / name
        if not src.is_file():
            missing.append(name)
            continue
        entries.append(copy_file_ro(src, dest_dir / name))

    demo = logs / "demo_state.json"
    if demo.is_file():
        entries.append(extract_closed_snapshot(demo, dest_dir / "demo_closed_full.json"))
    else:
        missing.append("demo_state.json")

    # Integrity: copied sha must match source sha for binary copies
    mismatches = [
        e for e in entries
        if e.get("src_sha256") and e["src_sha256"] != e["sha256"]
    ]

    install()
    try:
        probe_after = write_probe_report(LAB_ROOT / "reports" / "iso01_probe_v24_post.txt")
    finally:
        uninstall()

    manifest: dict[str, Any] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dest_dir": str(dest_dir),
        "REAL_ORDERS": "no",
        "ISO_02": "unresolved",
        "probe_before_ok": probe_before.get("ok"),
        "probe_after_ok": probe_after.get("ok"),
        "baseline_sha": probe_after.get("baseline_sha_after") or probe_before.get("baseline_sha_before"),
        "files": entries,
        "missing": missing,
        "sha_mismatches": mismatches,
        "ok": (
            probe_after.get("ok") is True
            and not mismatches
            and "obs_events.jsonl" not in missing
            and "jupiter_midhold_marks.jsonl" not in missing
        ),
    }
    man_path = dest_dir / "MANIFEST.json"
    man_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (LAB_ROOT / "reports" / "v24_corpus_manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    manifest["manifest_path"] = str(man_path)
    return manifest
