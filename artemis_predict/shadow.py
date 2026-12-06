"""V24-T7 — shadow predictions → LAB jsonl only. No PAPER wiring. No promotion."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from artemis_fin.guard import LAB_ROOT, assert_lab_write
from artemis_predict.labels_p1 import label_extreme_loss, label_no_exit_route

SHADOW_PATH = LAB_ROOT / "reports" / "shadow_predictions.jsonl"


def _rule_liq_score(row: Mapping[str, Any]) -> dict[str, Any]:
    """Deterministic C-RULE-LIQ stub — not a trained model."""
    lab = label_no_exit_route(row)
    score = 1.0 if lab.value == 1 else (0.0 if lab.value == 0 else None)
    return {
        "model_id": "C-RULE-LIQ",
        "score": score,
        "label_kind": lab.kind,
        "label_value": lab.value,
        "trained": False,
    }


def _rule_enr_stub(row: Mapping[str, Any]) -> dict[str, Any]:
    lab = label_extreme_loss(row)
    # Higher score = safer (inverse of extreme). Unknown → null.
    if lab.value < 0:
        score = None
    else:
        score = 1.0 - float(lab.value)
    return {
        "model_id": "C-RULE-ENR",
        "score": score,
        "label_kind": lab.kind,
        "label_value": lab.value,
        "trained": False,
    }


def shadow_predict_row(row: Mapping[str, Any], *, channel: str) -> dict[str, Any]:
    if channel == "midhold":
        pred = _rule_liq_score(row)
    elif channel == "closed":
        pred = _rule_enr_stub(row)
    else:
        pred = {"model_id": "NONE", "score": None, "trained": False, "error": "unknown_channel"}
    return {
        "ts_shadow": datetime.now(timezone.utc).isoformat(),
        "channel": channel,
        "mint": row.get("mint"),
        "REAL_ORDERS": "no",
        "promotion": False,
        **pred,
    }


def append_shadow(path: Path, record: Mapping[str, Any]) -> None:
    assert_lab_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(dict(record), ensure_ascii=False) + "\n")


def run_shadow_batch(
    rows: list[Mapping[str, Any]],
    *,
    channel: str,
    path: Path | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    target = path or SHADOW_PATH
    n = 0
    for row in rows[:limit]:
        append_shadow(target, shadow_predict_row(row, channel=channel))
        n += 1
    return {
        "path": str(target),
        "n_written": n,
        "channel": channel,
        "trained": False,
        "wired_to_paper": False,
    }
