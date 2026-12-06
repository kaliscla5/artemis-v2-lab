"""Financial labels — reuse V2.1 books. Never invent confirmed loss from missing quote."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping

from artemis_fin.books import confirmed_pnl_usd, pnl_proxy_usd

KIND_CONFIRMED = "confirmed"
KIND_PROXY = "proxy"
KIND_SIMULATED = "simulated"
KIND_THEORETICAL = "theoretical"
KIND_EXECUTABLE_EST = "executable_est"
KIND_UNSELLABLE = "unsellable"
KIND_UNKNOWN = "unknown"

# Derived exit subtypes (V2.4) — see artemis_data.collapse_labels.DEFINITION
KIND_COLLAPSE_GAP = "collapse_gap"
KIND_COLLAPSE_SLIDE = "collapse_slide"
KIND_COLLAPSE_NO_MARK = "collapse_no_mark"
KIND_COLLAPSE_AT_ENTRY = "collapse_at_entry"


@dataclass
class FinancialLabel:
    kind: str
    value_usd: float | None
    sol_multiple: float | None
    fee_usd: float | None
    impact_pct: float | None
    impact_haircut_usd: float | None
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def label_from_closed(row: Mapping[str, Any]) -> FinancialLabel:
    """Label a closed/fill row. Simulated vs executed distinguished by caller metadata."""
    notes: list[str] = []
    confirmed = confirmed_pnl_usd(row)
    proxy = pnl_proxy_usd(row)
    sol_m = _f(row.get("sol_multiple"))
    fee = _f(row.get("fee_usd"))
    impact = _f(row.get("impact_pct") if row.get("impact_pct") is not None else row.get("priceImpactPct"))
    haircut = None
    size = _f(row.get("size_usd"))
    if confirmed is not None and impact is not None and size is not None:
        # informational haircut on confirmed — does not invent PnL
        haircut = round(abs(confirmed) * max(0.0, float(impact)), 10)
        notes.append("impact_haircut_on_abs_confirmed_informational")
    if fee is not None and confirmed is not None:
        notes.append("fee_present_not_double_counted")

    if row.get("unsellable") or row.get("sellable_frac") == 0 or str(row.get("reason") or "").startswith("midhold_unsellable"):
        return FinancialLabel(KIND_UNSELLABLE, None, sol_m, fee, impact, haircut, notes + ["unsellable_no_confirmed_pnl"])

    if confirmed is not None:
        kind = KIND_SIMULATED if row.get("label_channel") == "simulated" else KIND_CONFIRMED
        if row.get("label_channel") == "executed" or row.get("out_lamports") is not None:
            if row.get("label_channel") != "simulated":
                kind = KIND_CONFIRMED
        return FinancialLabel(kind, confirmed, sol_m, fee, impact, haircut, notes)

    if proxy is not None:
        return FinancialLabel(KIND_PROXY, proxy, sol_m, fee, impact, haircut, notes + ["proxy_only_no_out_lamports"])

    return FinancialLabel(KIND_UNKNOWN, None, sol_m, fee, impact, haircut, notes + ["unknown_outcome"])


def theoretical_label(ret: float | None, *, source: str) -> FinancialLabel:
    return FinancialLabel(
        KIND_THEORETICAL,
        None if ret is None else float(ret),
        None,
        None,
        None,
        None,
        [f"counterfactual:{source}", "not_executable"],
    )


def executable_est_label(ret: float | None, *, source: str) -> FinancialLabel:
    return FinancialLabel(
        KIND_EXECUTABLE_EST,
        None if ret is None else float(ret),
        None,
        None,
        None,
        None,
        [f"counterfactual_est:{source}", "not_a_fill"],
    )


def missing_quote_is_not_loss() -> FinancialLabel:
    return FinancialLabel(KIND_UNKNOWN, None, None, None, None, None, ["missing_quote_not_confirmed_loss"])
