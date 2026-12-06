"""P3 — Intégrité gates + registre affirmations."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

FORBIDDEN_IN_AUDIT = frozenset({"MATURE", "PHASE9", "PHASE 9"})

# Barrage audit explicite : reste True jusqu'à mandat humain distinct (ALLOW_FORWARD_EMIT).
# N'émet pas FORWARD_VALIDATED tant que ce flag et APPROVALS + prereg complet ne sont pas levés.
AUDIT_FORWARD_HARD_BLOCK = True


def load_gates(root: Path) -> dict[str, Any]:
    path = root / "gates/gates.lock.json"
    if not path.exists():
        raise FileNotFoundError("gates.lock.json manquant")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("gates.lock.json invalide")
    return data


def assert_gates_schema(gates: dict[str, Any]) -> None:
    for key in ("version", "allowed_claim_classes", "forbidden_labels_in_audit_reports"):
        if key not in gates:
            raise AssertionError(f"gates.lock missing {key}")
    forbidden = set(gates.get("forbidden_labels_in_audit_reports") or [])
    if not FORBIDDEN_IN_AUDIT.issubset({x.upper() for x in forbidden}):
        raise AssertionError("MATURE/PHASE9 must stay forbidden in audit reports")


def audit_text_clean(text: str) -> list[str]:
    """Retourne labels interdits trouvés."""
    hits = []
    upper = text.upper()
    for label in FORBIDDEN_IN_AUDIT:
        if label in upper:
            hits.append(label)
    return hits


def may_emit_forward_validated(
    *,
    prereg_ok: bool,
    forward_result: dict[str, Any],
    approvals_signed: bool = False,
) -> bool:
    """True seulement si prereg/scellé OK, APPROVALS signés, et pas de barrage audit actif."""
    if not prereg_ok:
        return False
    if forward_result.get("prereg_errors"):
        return False
    sealed_cfg = forward_result.get("sealed")  # optional
    if sealed_cfg is True and not forward_result.get("sealed_ok"):
        return False
    prerequisites_ok = True
    return prerequisites_ok and approvals_signed and not AUDIT_FORWARD_HARD_BLOCK


def format_affirmation(
    claim_id: str,
    claim_class: str,
    artefact: str,
    gate_id: str,
    note: str,
) -> str:
    return (
        f"| {claim_id} | {claim_class} | `{artefact}` | `{gate_id}` | {note} |"
    )


def bootstrap_affirmations_registry(root: Path) -> Path:
    out = root / "logs/audit/affirmations_registry.md"
    gates = load_gates(root)
    classes = ", ".join(gates.get("allowed_claim_classes") or [])
    body = f"""# Registre affirmations audit (séparé du registre EXP ops)

Ne remplace pas `logs/ai_yield_goal_experiment_registry.md`.

Classes autorisées (gates v{gates.get('version')}): {classes}.

| claim_id | class | artefact_path | gate_id | note |
|----------|-------|---------------|---------|------|
| Y56-paper-stack | VALIDATED_STACK_CLAIM | `logs/ai_yield_goal_exp_y56.json` | INTERNAL_GATE | Paper only — pas edge live |
| demo-REAL_ORDERS-process | WIRED | `windows/lancer_demo.py` | INTERNAL_GATE | Process démo force no — fichier .env non lu |

"""
    out.parent.mkdir(parents=True, exist_ok=True)
    if not out.exists():
        out.write_text(body, encoding="utf-8")
    return out