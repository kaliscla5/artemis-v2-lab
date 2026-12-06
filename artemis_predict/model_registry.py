"""V24-T8 — model cards A/B/C/D. Empty train. No promotion."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from artemis_fin.guard import LAB_ROOT, assert_lab_write

REGISTRY_PATH = LAB_ROOT / "reports" / "model_registry_v24.json"


@dataclass
class ModelCard:
    model_id: str
    family: str
    role: str  # champion_ops | baseline | rules | challenger
    trained: bool = False
    artifact_sha256: str | None = None
    features: list[str] = field(default_factory=list)
    target: str | None = None
    status: str = "registered"
    edge_claim: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def default_registry() -> list[ModelCard]:
    return [
        ModelCard(
            model_id="A-COMBO",
            family="v1_ops",
            role="champion_ops",
            trained=False,
            status="frozen_ops",
            notes=["V1 combo intouchable", "not a LAB model"],
        ),
        ModelCard(
            model_id="B-RAND",
            family="random",
            role="baseline",
            trained=False,
            notes=["uniform under V1 constraints"],
        ),
        ModelCard(
            model_id="C-RULE-LIQ",
            family="rules",
            role="rules",
            trained=False,
            features=["midhold.quote_status", "impact_pct"],
            target="no_exit_route",
            notes=["deterministic stub"],
        ),
        ModelCard(
            model_id="C-RULE-ENR",
            family="rules",
            role="rules",
            trained=False,
            status="REJECTED",
            features=["confirmed_pnl", "size_usd"],
            target="extreme_loss",
            notes=[
                "REJECTED: lit l'outcome (extreme_loss label on closed)",
                "not a pre-entry predictive rule",
                "deterministic stub retained for autopsy only",
            ],
        ),
        ModelCard(
            model_id="D-LIQ-1",
            family="logistic_or_rules",
            role="challenger",
            trained=False,
            status="candidate_untrained",
            target="no_exit_route|extreme_loss",
            notes=["blocked: need holdout + embargo + GO train"],
        ),
        ModelCard(
            model_id="D-ENR-1",
            family="regularized",
            role="challenger",
            trained=False,
            status="candidate_untrained",
            target="confirmed_pnl_distribution",
            notes=["n_closed small", "no claim"],
        ),
        ModelCard(
            model_id="D-REG-1",
            family="descriptive",
            role="challenger",
            trained=False,
            status="descriptive_only",
            notes=["not a dollar model"],
        ),
        ModelCard(
            model_id="D-RANK-ML",
            family="boosting",
            role="challenger",
            trained=False,
            status="deprioritized",
            notes=["Y74 negative", "paper_p missing on events"],
        ),
    ]


def write_registry(path: Path | None = None) -> dict[str, Any]:
    target = path or REGISTRY_PATH
    assert_lab_write(target)
    cards = [c.to_dict() for c in default_registry()]
    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "REAL_ORDERS": "no",
        "training_enabled": False,
        "promotion": False,
        "models": cards,
        "n_trained": sum(1 for c in cards if c["trained"]),
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
