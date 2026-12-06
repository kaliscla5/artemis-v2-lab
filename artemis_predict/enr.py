"""V24-T4 — Expected Net Return estimator (offline, no edge claim).

Distinguishes confirmed / proxy / theoretical. Outputs a distribution sketch,
not a hit-rate alone.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping, Sequence

from artemis_data.labels import KIND_CONFIRMED, KIND_PROXY, KIND_THEORETICAL, label_from_closed
from artemis_fin.books import confirmed_pnl_usd


@dataclass
class ENREstimate:
    n: int
    n_mints: int
    mean_pnl: float | None
    median_pnl: float | None
    p10: float | None
    p90: float | None
    win_rate: float | None
    extreme_loss_rate: float | None
    mean_fee: float | None
    kind_mix: dict[str, int]
    claim_allowed: bool
    notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _quantile(sorted_vals: Sequence[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    idx = int(round(q * (len(sorted_vals) - 1)))
    idx = max(0, min(len(sorted_vals) - 1, idx))
    return float(sorted_vals[idx])


def estimate_enr(
    closed: Iterable[Mapping[str, Any]],
    *,
    extreme_frac: float = -0.80,
    min_n_for_claim: int = 10_000,  # deliberately high — claim blocked in V2.4
) -> ENREstimate:
    pnls: list[float] = []
    fees: list[float] = []
    kinds: dict[str, int] = {}
    mints: set[str] = set()
    wins = 0
    extreme = 0
    notes = [
        "offline_estimate_only",
        "not_a_financial_edge_claim",
        "hit_rate_alone_is_not_edge",
    ]

    for row in closed:
        lab = label_from_closed(row)
        kinds[lab.kind] = kinds.get(lab.kind, 0) + 1
        mint = row.get("mint")
        if mint:
            mints.add(str(mint))
        pnl = confirmed_pnl_usd(row)
        if pnl is None and lab.kind == KIND_PROXY and lab.value_usd is not None:
            pnl = float(lab.value_usd)
            notes.append("includes_proxy_pnl")
        if pnl is None:
            continue
        if lab.kind == KIND_THEORETICAL:
            notes.append("skipped_theoretical_in_enr_core")
            continue
        pnls.append(float(pnl))
        if pnl > 0:
            wins += 1
        size = row.get("size_usd")
        try:
            size_f = float(size) if size is not None else None
        except (TypeError, ValueError):
            size_f = None
        if size_f and size_f > 0 and (pnl / size_f) <= extreme_frac:
            extreme += 1
        if lab.fee_usd is not None:
            fees.append(float(lab.fee_usd))

    n = len(pnls)
    sorted_p = sorted(pnls)
    claim = False  # always false in V2.4 implementation
    if n >= min_n_for_claim:
        notes.append("n_ge_min_but_claim_still_blocked_without_holdout")
    return ENREstimate(
        n=n,
        n_mints=len(mints),
        mean_pnl=(sum(pnls) / n) if n else None,
        median_pnl=_quantile(sorted_p, 0.5),
        p10=_quantile(sorted_p, 0.10),
        p90=_quantile(sorted_p, 0.90),
        win_rate=(wins / n) if n else None,
        extreme_loss_rate=(extreme / n) if n else None,
        mean_fee=(sum(fees) / len(fees)) if fees else None,
        kind_mix=kinds,
        claim_allowed=claim,
        notes=list(dict.fromkeys(notes)),
    )


def enr_components_template() -> dict[str, str]:
    """Document the ENR formula fields — values filled when data allows."""
    return {
        "P_win": "empirical win rate on confirmed",
        "E_gain_win": "mean pnl | pnl>0",
        "P_loss": "1 - P_win - P_extreme_approx",
        "E_loss": "mean pnl | pnl<=0",
        "P_total_loss": "extreme_loss_rate proxy",
        "E_fees": "mean fee if logged",
        "E_slip": "unavailable unless logged",
        "E_impact": "midhold impact distribution — separate",
        "P_unsellable": "midhold no_exit_route mint rate",
        "channel": "confirmed≠proxy≠theoretical≠simulated",
    }
