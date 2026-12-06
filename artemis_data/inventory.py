"""INV-01 — machine-readable source catalog for LAB fixtures."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

LAB = Path(r"E:\artémis\artemis-v2-lab")
SNAPSHOT = LAB / "fixtures" / "data" / "snapshot"


def _sha(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_inventory() -> dict[str, Any]:
    files = {
        "obs_events_sample": SNAPSHOT / "obs_events_sample.jsonl",
        "jupiter_midhold_sample": SNAPSHOT / "jupiter_midhold_sample.jsonl",
        "demo_closed_snapshot": SNAPSHOT / "demo_closed_snapshot.json",
        "combo_meta": SNAPSHOT / "ai_yield_combo_v1_meta.json",
        "paper_scorer_meta": SNAPSHOT / "paper_scorer_meta.json",
    }
    catalog = []
    for name, path in files.items():
        catalog.append({
            "id": name,
            "path": str(path.relative_to(LAB)).replace("\\", "/"),
            "exists": path.is_file(),
            "bytes": path.stat().st_size if path.is_file() else 0,
            "sha256": _sha(path),
            "mutable_bot_pc": False,
            "cost": 0,
            "api": False,
        })
    return {
        "inventory_version": "v2.3.0",
        "lab_root": str(LAB),
        "sources": catalog,
        "live_bot_pc_reads": "snapshot_copy_only",
        "notes": [
            "Historical bot-pc logs are not mutated.",
            "ISO-02 system isolation is NOT claimed resolved.",
        ],
    }


def write_inventory(path: Path | None = None) -> dict[str, Any]:
    payload = build_inventory()
    target = path or (LAB / "reports" / "data_inventory.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
