"""PnL démo dérivé — aligné AUDIT_PLAN P1/P5/P6 (sans toucher le moteur)."""

from __future__ import annotations

from typing import Any, Mapping

PNL_FORMULA_ID = "sol_multiple_size_usd_v1"
PNL_FORMULA_DOC = "(sol_multiple - 1.0) * size_usd"
# Haircut label→exec (P5) : facteur documenté ; pas une décision ops.
DEFAULT_EXEC_HAIRCUT = 0.85  # TODO humain : APPROVALS.md / gates


def pnl_derivation_note() -> str:
    return (
        f"Formule provisoire `{PNL_FORMULA_DOC}` — pas de champ `pnl_usd` sur closed ; "
        "validation humaine requise (gates/APPROVALS.md)."
    )


def _float(row: Mapping[str, Any], key: str) -> float | None:
    try:
        v = row.get(key)
        if v is None:
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def is_rug_proxy(row: Mapping[str, Any], *, prefer_sol: bool = True) -> bool:
    """Proxy rug / wipe : mult<=0 ou reason mention rug (sans RPC)."""
    reason = str(row.get("reason") or "").lower()
    if "rug" in reason or reason == "anti_rug":
        return True
    mult = _float(row, "sol_multiple") if prefer_sol else _float(row, "listed_multiple")
    if mult is None:
        mult = _float(row, "listed_multiple")
    return mult is not None and mult <= 0.0


def closed_pnl_usd(
    row: Mapping[str, Any],
    *,
    prefer_sol: bool = True,
) -> float | None:
    """PnL exécutable estimé depuis closed démo (proxy, pas fill Jupiter)."""
    size = _float(row, "size_usd")
    if size is None or size < 0:
        return None
    mult = _float(row, "sol_multiple") if prefer_sol else None
    if mult is None:
        mult = _float(row, "listed_multiple")
    if mult is None:
        return None
    # mult=0 → perte totale stake (rug proxy)
    return (mult - 1.0) * size


def classify_wl(pnl: float, *, flat_eps: float = 1e-9) -> str:
    if pnl > flat_eps:
        return "win"
    if pnl < -flat_eps:
        return "loss"
    return "flat"


def apply_exec_haircut(pnl_label: float, haircut: float = DEFAULT_EXEC_HAIRCUT) -> float:
    return pnl_label * haircut