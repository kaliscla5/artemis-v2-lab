"""V24-T3 — P1 labels: extreme loss / no_exit_route / unknown.

Reproducible. Never fabricates missing outcomes. Distinguishes rug_confirmed
(requires explicit signal — else unknown).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping

from artemis_data.liquidity import parse_midhold_row
from artemis_fin.books import confirmed_pnl_usd

LABEL_EXTREME_LOSS = "extreme_loss"
LABEL_NO_EXIT = "no_exit_route"
LABEL_RUG_CONFIRMED = "rug_confirmed"
LABEL_UNKNOWN = "outcome_unknown"
LABEL_OK = "not_extreme"

# Pre-registered threshold (fraction of size). Documented — not tuned for claim.
EXTREME_LOSS_FRAC = -0.80


@dataclass
class P1Label:
    kind: str
    value: int  # 1 positive class, 0 negative, -1 unknown
    mint: str | None
    evidence: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def label_extreme_loss(
    row: Mapping[str, Any],
    *,
    threshold_frac: float = EXTREME_LOSS_FRAC,
) -> P1Label:
    """1 if confirmed_pnl / size <= threshold; unknown if no confirmed fill."""
    mint = str(row.get("mint") or "") or None
    size = row.get("size_usd")
    try:
        size_f = float(size) if size is not None else None
    except (TypeError, ValueError):
        size_f = None
    pnl = confirmed_pnl_usd(row)
    if pnl is None or size_f is None or size_f <= 0:
        return P1Label(LABEL_UNKNOWN, -1, mint, ["no_confirmed_pnl_or_size"])
    frac = pnl / size_f
    if frac <= threshold_frac:
        return P1Label(LABEL_EXTREME_LOSS, 1, mint, [f"frac={frac:.6f}", f"thr={threshold_frac}"])
    return P1Label(LABEL_OK, 0, mint, [f"frac={frac:.6f}"])


def label_no_exit_route(row: Mapping[str, Any]) -> P1Label:
    """Hold-time label from midhold row or closed reason."""
    mint = str(row.get("mint") or "") or None
    reason = str(row.get("reason") or "").lower()
    if reason in {"unsellable", "no_route", "missing_route", "midhold_unsellable"}:
        return P1Label(LABEL_NO_EXIT, 1, mint, [f"reason={reason}"])
    obs = parse_midhold_row(row)
    if obs is None:
        return P1Label(LABEL_UNKNOWN, -1, mint, ["unparseable_midhold"])
    if obs.quote_status == "unsellable" or obs.unsellable_risk:
        return P1Label(LABEL_NO_EXIT, 1, mint, [f"quote_status={obs.quote_status}"])
    if obs.quote_status in {"unpriced", "stale"}:
        return P1Label(LABEL_UNKNOWN, -1, mint, [f"quote_status={obs.quote_status}"])
    return P1Label(LABEL_OK, 0, mint, [f"quote_status={obs.quote_status}"])


def label_rug_confirmed(row: Mapping[str, Any]) -> P1Label:
    """Only if explicit on-chain rug signal logged — else unknown (never invent)."""
    mint = str(row.get("mint") or "") or None
    flag = row.get("rug_confirmed") or row.get("onchain_rug")
    if flag is True or str(flag).lower() in {"1", "true", "yes"}:
        return P1Label(LABEL_RUG_CONFIRMED, 1, mint, ["explicit_flag"])
    return P1Label(LABEL_UNKNOWN, -1, mint, ["no_explicit_rug_signal"])


def summarize_p1_closed(closed: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    n = 0
    extreme = 0
    ok = 0
    unknown = 0
    mints: set[str] = set()
    for row in closed:
        n += 1
        lab = label_extreme_loss(row)
        if lab.mint:
            mints.add(lab.mint)
        if lab.value == 1:
            extreme += 1
        elif lab.value == 0:
            ok += 1
        else:
            unknown += 1
    return {
        "n_rows": n,
        "n_mints": len(mints),
        "extreme_loss": extreme,
        "not_extreme": ok,
        "unknown": unknown,
        "threshold_frac": EXTREME_LOSS_FRAC,
        "independent_n_note": "use n_mints for dependence-aware inference",
    }


def summarize_p1_midhold(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    n = 0
    pos = 0
    neg = 0
    unk = 0
    mints_pos: set[str] = set()
    mints_all: set[str] = set()
    for row in rows:
        n += 1
        lab = label_no_exit_route(row)
        if lab.mint:
            mints_all.add(lab.mint)
        if lab.value == 1:
            pos += 1
            if lab.mint:
                mints_pos.add(lab.mint)
        elif lab.value == 0:
            neg += 1
        else:
            unk += 1
    return {
        "n_rows": n,
        "n_mints": len(mints_all),
        "no_exit_route_rows": pos,
        "ok_rows": neg,
        "unknown_rows": unk,
        "n_mints_with_no_exit": len(mints_pos),
        "note": "rows are dependent within mint",
    }
