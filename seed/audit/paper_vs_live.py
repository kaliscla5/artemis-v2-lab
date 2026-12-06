"""P1 — Réconciliation paper vs live démo (lecture disque, pas d'edge claim)."""

from __future__ import annotations

import json
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .era import EraConfig, era_disclaimer
from .pnl import PNL_FORMULA_DOC, closed_pnl_usd, pnl_derivation_note

PAPER_PATHS = (
    "logs/ai_paper_edge_latest.json",
    "logs/ai_yield_goal_exp_y56.json",
)


def _load_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _paper_y56_metrics(root: Path) -> dict[str, Any]:
    y56 = _load_json(root / "logs/ai_yield_goal_exp_y56.json")
    if not isinstance(y56, dict):
        return {"class": "INSUFFISANT", "reason": "EXP-Y56 JSON absent"}
    test = y56.get("test") or {}
    hold = y56.get("holdout") or {}
    wf = y56.get("wf") or []
    wf_beats = sum(1 for w in wf if w.get("beats")) if wf else 0
    return {
        "class": "FAIT",
        "decision_artefact": y56.get("decision"),
        "phase9_artefact": y56.get("phase9"),
        "test_n": test.get("n"),
        "test_dual_eur": test.get("dual"),
        "holdout_n": hold.get("n"),
        "holdout_dual_eur": hold.get("dual"),
        "wf_frac": y56.get("wf_frac"),
        "wf_beats": f"{wf_beats}/{len(wf)}" if wf else "NON DÉMONTRABLE",
        "scope_note": "Paper/backtest artefact — ne prouve pas edge live.",
    }


def _live_aggregates(closed: list[dict]) -> dict[str, Any]:
    if not closed:
        return {"class": "INSUFFISANT", "n_closed": 0}
    sol_mults = []
    stakes = []
    pnls = []
    with_demo_edge = 0
    missing_pnl_field = 0
    for row in closed:
        if row.get("demo_edge"):
            with_demo_edge += 1
        if row.get("pnl_usd") is None and row.get("pnl") is None:
            missing_pnl_field += 1
        try:
            sol_mults.append(float(row["sol_multiple"]))
        except (KeyError, TypeError, ValueError):
            pass
        de = row.get("demo_edge") or {}
        if de.get("stake"):
            stakes.append(str(de["stake"]))
        p = closed_pnl_usd(row)
        if p is not None:
            pnls.append(p)
    n = len(closed)
    agg: dict[str, Any] = {
        "class": "FAIT",
        "n_closed": n,
        "demo_edge_coverage": f"{with_demo_edge}/{n}",
        "missing_native_pnl_usd": f"{missing_pnl_field}/{n}",
        "pnl_formula": PNL_FORMULA_DOC,
    }
    if sol_mults:
        agg["mean_sol_multiple"] = round(statistics.mean(sol_mults), 4)
        agg["median_sol_multiple"] = round(statistics.median(sol_mults), 4)
        agg["frac_sol_ge_1"] = round(sum(1 for m in sol_mults if m >= 1.0) / len(sol_mults), 4)
    if pnls:
        agg["sum_pnl_usd_derived"] = round(sum(pnls), 2)
        agg["mean_pnl_usd_derived"] = round(statistics.mean(pnls), 2)
    if stakes:
        from collections import Counter

        agg["stake_mix"] = dict(Counter(stakes))
    return agg


def _gap_assessment(paper: dict, live: dict) -> list[str]:
    lines = []
    lines.append("## Classification écart (pas de verdict edge)")
    lines.append("")
    if paper.get("class") != "FAIT" or live.get("class") != "FAIT":
        lines.append("- **NON DÉMONTRABLE** : données paper ou live insuffisantes.")
        return lines
    lines.append(
        "- **FAIT** : paper Y56 = label artefact `VALIDATED_STACK_CLAIM` sur **simulation** ; "
        "live = cohorte démo fermée distincte (n faible)."
    )
    lines.append(
        "- **HYPOTHÈSE** : écart attendu paper↔live (path MTM, n, refuses) — **ne pas** "
        "interpréter comme invalidation/validation live."
    )
    lines.append("- **INSUFFISANT** : appariement trade-à-trade sans timestamps close.")
    p_n = paper.get("test_n") or paper.get("holdout_n")
    l_n = live.get("n_closed")
    if p_n and l_n:
        lines.append(f"- Paper n≈{p_n} vs live n={l_n} — pas de test statistique ici (voir P2/P4).")
    return lines


def build_gap_report(root: Path) -> str:
    root = Path(root)
    era = EraConfig()
    state = _load_json(root / "logs/demo_state.json") or {}
    closed = state.get("closed") if isinstance(state, dict) else []
    closed = closed if isinstance(closed, list) else []
    has_ts = any("close_ts" in r or "closed_at" in r for r in closed if isinstance(r, dict))

    paper = _paper_y56_metrics(root)
    live = _live_aggregates([r for r in closed if isinstance(r, dict)])
    backup_exists = era.backup_path(root / "logs").exists()

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "# Paper vs live gap — memecoin-pc démo",
        "",
        f"Généré : `{now}` (UTC). **Ne conclut pas** à un edge live.",
        "",
        "## Méthode",
        "",
        f"- {pnl_derivation_note()}",
        f"- {era_disclaimer(has_ts)}",
        f"- Backup fresh : `{'EXISTE' if backup_exists else 'INTROUVABLE'}` ({era.fresh_backup_name}).",
        "",
        "## Paper (artefacts disque)",
        "",
        "```json",
        json.dumps(paper, ensure_ascii=False, indent=2),
        "```",
        "",
        "## Live (`demo_state.closed`)",
        "",
        "```json",
        json.dumps(live, ensure_ascii=False, indent=2),
        "```",
        "",
    ]
    lines.extend(_gap_assessment(paper, live))
    lines.extend(
        [
            "",
            "## Limites",
            "",
            "- Pas de re-sim, pas de reconstitution historique.",
            "- `demo_run.log` INTROUVABLE — trous temporels possibles.",
            "- Claims chat / Cerveau = pistes seulement.",
            "",
        ]
    )
    return "\n".join(lines)


def write_gap_report(root: Path, out: Path | None = None) -> Path:
    root = Path(root)
    out = out or (root / "logs/audit/paper_vs_live_gap.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_gap_report(root), encoding="utf-8")
    return out


if __name__ == "__main__":
    p = write_gap_report(Path(__file__).resolve().parent.parent)
    print(p)