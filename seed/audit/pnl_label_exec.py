"""P5 — PnL label vs exécutable (rapport, sans mod ops)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .pnl import DEFAULT_EXEC_HAIRCUT, apply_exec_haircut, closed_pnl_usd, is_rug_proxy

HAIRCUT_NOTE = (
    f"Haircut provisoire ×{DEFAULT_EXEC_HAIRCUT} sur proxy label — "
    "TODO humain gates/APPROVALS.md"
)


def compare_closed_row(row: dict[str, Any]) -> dict[str, Any]:
    pnl_exec = closed_pnl_usd(row, prefer_sol=True)
    listed = closed_pnl_usd(row, prefer_sol=False)
    rug = is_rug_proxy(row)
    out: dict[str, Any] = {
        "has_exec_proxy": pnl_exec is not None,
        "pnl_label_proxy": pnl_exec,
        "pnl_exec_est": apply_exec_haircut(pnl_exec) if pnl_exec is not None else None,
        "listed_proxy": listed,
        "exec_source": "sol_multiple",
        "gap_label_minus_exec_est": None,
        "missing_mark": pnl_exec is None,
        "rug_proxy": rug,
        "hypothesis": (
            "Proxy sol_multiple — pas PnL label ML ; haircut ≠ slippage mesuré."
        ),
    }
    if pnl_exec is not None and out["pnl_exec_est"] is not None:
        out["gap_label_minus_exec_est"] = round(pnl_exec - out["pnl_exec_est"], 4)
    if (
        pnl_exec is not None
        and listed is not None
        and abs(pnl_exec - listed) > 1e-6
    ):
        out["sol_vs_listed_divergence"] = True
    return out


def build_report(root: Path) -> str:
    root = Path(root)
    state_path = root / "logs/demo_state.json"
    if not state_path.exists():
        body = "INSUFFISANT : demo_state absent"
        return f"# PnL label vs exécutable\n\n{body}\n"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    closed = [r for r in (state.get("closed") or []) if isinstance(r, dict)]
    rows = [compare_closed_row(r) for r in closed]
    n_joint = sum(1 for r in rows if r["has_exec_proxy"])
    diverge = sum(1 for r in rows if r.get("sol_vs_listed_divergence"))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary = {
        "n_closed": len(closed),
        "n_with_exec_proxy": n_joint,
        "n_sol_listed_diverge": diverge,
        "haircut": DEFAULT_EXEC_HAIRCUT,
        "haircut_note": HAIRCUT_NOTE,
        "coverage_note": "Pas de join followup/labels ici — INSUFFISANT pour label ML exact.",
    }
    lines = [
        "# PnL label vs exécutable — démo",
        "",
        f"Généré `{now}` UTC. **Ne fusionne pas** label paper et PnL exec.",
        "",
        "## Résumé",
        "",
        "```json",
        json.dumps(summary, indent=2),
        "```",
        "",
        "## Méthode",
        "",
        "- `pnl_label_proxy` = `(sol_multiple-1)*size_usd` (proxy faute de label joint).",
        f"- {HAIRCUT_NOTE}",
        "- Priorité `sol_multiple` sur `listed_multiple` (thème Y69).",
        "- Marks Jupiter absents sur closed → `MISSING_MARK` au niveau trade si proxy impossible.",
        "",
        "## Limites",
        "",
        "- Pas de RPC, pas de mod stops/sizing.",
        "- Join `obs_followups` non reconstitué.",
        "",
    ]
    return "\n".join(lines)


def write_report(root: Path, out: Path | None = None) -> Path:
    out = out or (root / "logs/audit/pnl_label_vs_executable.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_report(root), encoding="utf-8")
    return out


if __name__ == "__main__":
    p = write_report(Path(__file__).resolve().parent.parent)
    print(p)