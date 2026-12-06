"""LIQ-01 — offline liquidity intelligence from midhold fixtures.

IMPACT COVERAGE CLARIFICATION
-----------------------------
The V2.3 inventory phrase \"impact ~96%\" meant:
  share of midhold JSONL rows where at least one mark dict contained an impact
  field (priceImpactPct / impact_pct / impact).
Example measurement (session 2026-11-25): 17242 / 18000 ≈ 0.958.

It does NOT mean:
  - average price impact equals 96%, nor
  - 96% of trades suffered catastrophic impact.

This module reports both:
  - impact_field_coverage (presence rate)
  - impact_pct distribution when present (actual Jupiter impact fractions)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from artemis_fin.books import STALE_SEC, classify_quote

IMPACT_COVERAGE_DEFINITION = (
    "impact_field_coverage = fraction of midhold rows with any impact field present; "
    "NOT mean(priceImpactPct)."
)


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def extract_impact(marks: Mapping[str, Any] | None) -> float | None:
    if not isinstance(marks, dict):
        return None
    for mark in marks.values():
        if not isinstance(mark, dict):
            continue
        for key in ("impact_pct", "priceImpactPct", "impact"):
            if mark.get(key) is not None:
                return _f(mark.get(key))
    return None


@dataclass
class LiqObservation:
    mint: str
    ts: float
    sol_multiple: float | None
    sellable_frac: float | None
    impact_pct: float | None
    impact_field_present: bool
    quote_status: str
    unsellable_risk: bool
    peak_multiple: float | None


def parse_midhold_row(row: Mapping[str, Any], *, now: float | None = None) -> LiqObservation | None:
    mint = str(row.get("mint") or "")
    ts = _f(row.get("ts"))
    if not mint or ts is None:
        return None
    marks = row.get("marks") if isinstance(row.get("marks"), dict) else {}
    impact = extract_impact(marks)
    sol_m = _f(row.get("sol_multiple"))
    sellable = _f(row.get("sellable_frac"))
    # Midhold jsonl stores sol_m/impact_pct inside marks — not Jupiter out_lamports.
    mark_payload = None
    reason = None
    ok_flag = None
    if marks:
        for key in ("1", "1.0", "0.5"):
            if key in marks and isinstance(marks[key], dict):
                m = marks[key]
                reason = m.get("reason")
                ok_flag = m.get("ok")
                if sol_m is None:
                    sol_m = _f(m.get("sol_m"))
                if impact is None:
                    impact = _f(m.get("impact_pct") if m.get("impact_pct") is not None else m.get("priceImpactPct"))
                break
    age = float(now if now is not None else ts) - ts
    if reason in {"unsellable", "no_route", "missing_route"} or ok_flag is False and reason in {"unsellable", "dust"}:
        status = "unsellable"
    elif age > float(STALE_SEC):
        status = "stale"
    elif sol_m is None and ok_flag is not True:
        status = "unpriced"
    elif sellable is not None and 0 < sellable < 0.999:
        status = "partial"
    elif sol_m is not None or ok_flag is True:
        status = "ok"
    else:
        # fallback to V2.1 classifier if a quote-shaped payload exists
        mark_payload = {
            "out_lamports": (sol_m or 0) * 1_000_000_000 if sol_m is not None else None,
            "amount_quoted": 1000 if sellable is None else max(1.0, 1000 * float(sellable)),
            "balance": 1000,
            "quote_ts": ts,
            "sol_price_usd": 1.0,
            "priceImpactPct": impact,
            "reason": reason,
        }
        status = classify_quote(mark_payload, float(now if now is not None else ts), stale_sec=STALE_SEC)
    unsellable = bool(
        status == "unsellable"
        or (sellable is not None and sellable <= 0.05)
        or (sol_m is not None and sol_m <= 0.05)
    )
    return LiqObservation(
        mint=mint,
        ts=ts,
        sol_multiple=sol_m,
        sellable_frac=sellable,
        impact_pct=impact,
        impact_field_present=impact is not None,
        quote_status=status,
        unsellable_risk=unsellable,
        peak_multiple=_f(row.get("peak_multiple")),
    )


def summarize_liquidity(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    obs = [parse_midhold_row(r) for r in rows]
    obs = [o for o in obs if o is not None]
    n = len(obs)
    if n == 0:
        return {
            "n": 0,
            "impact_definition": IMPACT_COVERAGE_DEFINITION,
            "impact_field_coverage": None,
            "note": "empty",
        }
    impacts = [o.impact_pct for o in obs if o.impact_pct is not None]
    coverage = sum(1 for o in obs if o.impact_field_present) / n
    # degradation proxy: consecutive marks per mint with falling sellable_frac
    by_mint: dict[str, list[LiqObservation]] = {}
    for o in obs:
        by_mint.setdefault(o.mint, []).append(o)
    deg_events = 0
    for mint, series in by_mint.items():
        series = sorted(series, key=lambda x: x.ts)
        for a, b in zip(series, series[1:]):
            if a.sellable_frac is not None and b.sellable_frac is not None:
                if b.sellable_frac < a.sellable_frac - 1e-9:
                    deg_events += 1
    return {
        "n": n,
        "n_unique_mints": len(by_mint),
        "impact_definition": IMPACT_COVERAGE_DEFINITION,
        "impact_field_coverage": round(coverage, 6),
        "impact_pct_n": len(impacts),
        "impact_pct_mean": round(sum(impacts) / len(impacts), 6) if impacts else None,
        "impact_pct_p50": round(sorted(impacts)[len(impacts) // 2], 6) if impacts else None,
        "unsellable_risk_rate": round(sum(1 for o in obs if o.unsellable_risk) / n, 6),
        "quote_status_counts": _counts(o.quote_status for o in obs),
        "sellable_frac_missing_rate": round(sum(1 for o in obs if o.sellable_frac is None) / n, 6),
        "sol_m_missing_rate": round(sum(1 for o in obs if o.sol_multiple is None) / n, 6),
        "degradation_step_events": deg_events,
        "note": "hold-time observations only; never entry features for the same buy",
    }


def _counts(values) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[str(v)] = out.get(str(v), 0) + 1
    return out
