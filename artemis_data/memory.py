"""MEM-01 — Opportunity Memory. Refused ≠ executed. Theoretical ≠ fill."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping

from artemis_data.labels import (
    KIND_THEORETICAL,
    executable_est_label,
    label_from_closed,
    theoretical_label,
)
from artemis_data.leakage import TemporalLeakError, assert_feature_before_decision
from artemis_data.quality import audit_rows, event_key
from artemis_data.registry import FEATURE_SET_VERSION

DECISION_DETECTED = "detected"
DECISION_REFUSED = "refused"
DECISION_ACCEPTED = "accepted"
DECISION_CLOSED = "closed"


def make_opp_id(mint: str, detect_ts: float, era_id: str) -> str:
    raw = f"{mint}|{float(detect_ts):.6f}|{era_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def signals_at_decision(row: Mapping[str, Any], decision_ts: float) -> dict[str, Any]:
    """Only fields present on the decision row (as_of = row ts)."""
    ts = _f(row.get("ts") or row.get("detect_ts")) or decision_ts
    assert_feature_before_decision(ts, decision_ts, field="signals_row_ts")
    buys = _f(row.get("m5_buys"))
    sells = _f(row.get("m5_sells"))
    bsr = _f(row.get("buy_sell_ratio"))
    if bsr is None and buys is not None and sells is not None and sells > 0:
        bsr = buys / sells
    liq = _f(row.get("liquidity_usd") if row.get("liquidity_usd") is not None else row.get("liquidity"))
    age = _f(row.get("age_seconds") if row.get("age_seconds") is not None else row.get("age"))
    lar = None
    if liq is not None and age is not None and age > 0:
        lar = liq / (age / 60.0)
    sell_share = None
    if buys is not None and sells is not None and (buys + sells) > 0:
        sell_share = sells / (buys + sells)
    paper_p = _f(row.get("paper_p") if row.get("paper_p") is not None else row.get("p"))
    missing = []
    out = {
        "liquidity_usd": liq,
        "age_seconds": age,
        "m5_buys": buys,
        "m5_sells": sells,
        "m5_volume_usd": _f(row.get("m5_volume_usd") if row.get("m5_volume_usd") is not None else row.get("m5_volume")),
        "m5_change_pct": _f(row.get("m5_change_pct") if row.get("m5_change_pct") is not None else row.get("m5_change")),
        "buy_sell_ratio": bsr,
        "sell_share": sell_share,
        "lar": lar,
        "score": _f(row.get("score")),
        "price_usd": _f(row.get("price_usd") if row.get("price_usd") is not None else row.get("price")),
        "paper_p": paper_p,
        "available_ts": ts,
    }
    for k, v in out.items():
        if v is None and k != "available_ts":
            missing.append(k)
    out["missing"] = missing
    return out


@dataclass
class Opportunity:
    opp_id: str
    era_id: str
    mint: str
    symbol: str | None
    pair: str | None
    detect_ts: float
    decision: str
    refuse_reason: str | None
    paper_p: float | None
    signals_at_decision: dict[str, Any]
    stake_usd: float | None = None
    outcome_exec: dict[str, Any] | None = None
    outcome_theoretical: dict[str, Any] | None = None
    exit_liquidity: dict[str, Any] | None = None
    missing: list[str] = field(default_factory=list)
    risk_flags: list[str] = field(default_factory=list)
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _followup_theoretical(
    mint: str,
    detect_ts: float,
    followups: list[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Counterfactual only. Never kind=executed."""
    best = None
    for row in followups:
        if str(row.get("mint") or "") != mint:
            continue
        ts = _f(row.get("ts"))
        base = _f(row.get("base_ts") or row.get("detect_ts"))
        if ts is None:
            continue
        # followup must be after detect
        if base is not None and base + 1e-9 < detect_ts:
            continue
        if ts + 1e-9 < detect_ts:
            continue
        offset = _f(row.get("offset_sec"))
        if offset is not None and offset <= 0:
            continue
        chg = _f(row.get("price_change_pct_from_detect"))
        if chg is None:
            continue
        # prefer ~5m
        score = abs((offset or 0) - 300.0)
        if best is None or score < best[0]:
            best = (score, chg, offset, ts)
    if best is None:
        return None
    lab = theoretical_label(best[1] / 100.0 if abs(best[1]) > 1.5 else best[1], source="followup_price_change")
    # normalize: if value looks like percent (>1.5 abs as fraction unlikely for memecoin short), keep as fraction of 1 = pct/100 when |pct|>1.5
    return {
        "kind": KIND_THEORETICAL,
        "label": lab.to_dict(),
        "offset_sec": best[2],
        "followup_ts": best[3],
        "gap_kind": "counterfactual",
        "note": "price_change_is_not_executable_fill",
    }


def build_opportunities(
    events: Iterable[Mapping[str, Any]],
    *,
    era_id: str = "lab_snapshot",
    closed_rows: Iterable[Mapping[str, Any]] | None = None,
    feature_set_version: str = FEATURE_SET_VERSION,
) -> tuple[list[Opportunity], dict[str, Any]]:
    cleaned, qrep = audit_rows(events, required_fields=["mint"])
    detects: dict[str, dict[str, Any]] = {}
    refuses: list[dict[str, Any]] = []
    buys: list[dict[str, Any]] = []
    closes: list[dict[str, Any]] = []
    followups: list[dict[str, Any]] = []
    for row in cleaned:
        ev = str(row.get("event") or "")
        if ev == "detect":
            mint = str(row.get("mint") or "")
            ts = _f(row.get("ts") or row.get("detect_ts"))
            if mint and ts is not None:
                detects[f"{mint}|{ts}"] = row
        elif ev == "refuse":
            refuses.append(row)
        elif ev == "buy":
            buys.append(row)
        elif ev == "close":
            closes.append(row)
        elif ev == "followup":
            followups.append(row)

    closed_by_mint: dict[str, list[dict[str, Any]]] = {}
    for row in list(closed_rows or []) + closes:
        mint = str(row.get("mint") or "")
        if not mint:
            continue
        closed_by_mint.setdefault(mint, []).append(dict(row))

    opps: list[Opportunity] = []
    # Refused opportunities (independent per refuse event)
    for row in refuses:
        mint = str(row.get("mint") or "")
        ts = _f(row.get("ts") or row.get("detect_ts"))
        if not mint or ts is None:
            continue
        sig = signals_at_decision(row, ts)
        theo = _followup_theoretical(mint, ts, followups)
        opps.append(
            Opportunity(
                opp_id=make_opp_id(mint, ts, era_id + "|refuse"),
                era_id=era_id,
                mint=mint,
                symbol=row.get("symbol"),
                pair=row.get("pair"),
                detect_ts=ts,
                decision=DECISION_REFUSED,
                refuse_reason=str(row.get("refuse_reason") or row.get("reason") or "unknown"),
                paper_p=sig.get("paper_p"),
                signals_at_decision=sig,
                outcome_theoretical=theo,
                missing=list(sig.get("missing") or []),
                risk_flags=["refused_not_executed"],
                provenance={
                    "feature_set_version": feature_set_version,
                    "source_event": event_key(row),
                    "producer": "artemis_data.memory",
                },
            )
        )

    # Accepted = buy events (not the same as refuse)
    for row in buys:
        mint = str(row.get("mint") or "")
        ts = _f(row.get("ts") or row.get("opened_at") or row.get("detect_ts"))
        if not mint or ts is None:
            continue
        sig = signals_at_decision(row, ts)
        stake = _f(row.get("size_usd") or row.get("stake_usd"))
        outcome_exec = None
        exit_liq = None
        for cl in closed_by_mint.get(mint, []):
            c_ts = _f(cl.get("closed_at") or cl.get("ts"))
            o_ts = _f(cl.get("opened_at"))
            if o_ts is not None and abs(o_ts - ts) > 120:
                continue
            if c_ts is not None and c_ts < ts:
                continue
            lab = label_from_closed({**cl, "label_channel": "executed"})
            outcome_exec = {"kind": lab.kind, "label": lab.to_dict(), "closed_at": c_ts, "reason": cl.get("reason")}
            exit_liq = {
                "sol_multiple": cl.get("sol_multiple"),
                "listed_multiple": cl.get("listed_multiple"),
                "note": "listed_multiple_not_kpi",
            }
            break
        theo = _followup_theoretical(mint, ts, followups)
        flags = []
        if outcome_exec is None:
            flags.append("accepted_without_closed_match")
        opps.append(
            Opportunity(
                opp_id=make_opp_id(mint, ts, era_id + "|buy"),
                era_id=era_id,
                mint=mint,
                symbol=row.get("symbol"),
                pair=row.get("pair"),
                detect_ts=ts,
                decision=DECISION_ACCEPTED,
                refuse_reason=None,
                paper_p=sig.get("paper_p"),
                signals_at_decision=sig,
                stake_usd=stake,
                outcome_exec=outcome_exec,
                outcome_theoretical=theo,
                exit_liquidity=exit_liq,
                missing=list(sig.get("missing") or []),
                risk_flags=flags,
                provenance={
                    "feature_set_version": feature_set_version,
                    "source_event": event_key(row),
                    "producer": "artemis_data.memory",
                },
            )
        )

    # Detect-only (no refuse/buy yet) — memory of observation
    for key, row in detects.items():
        mint = str(row.get("mint") or "")
        ts = _f(row.get("ts") or row.get("detect_ts"))
        if not mint or ts is None:
            continue
        # skip if already covered by refuse/buy within 2s
        covered = False
        for o in opps:
            if o.mint == mint and abs(o.detect_ts - ts) < 2.0 and o.decision in {DECISION_REFUSED, DECISION_ACCEPTED}:
                covered = True
                break
        if covered:
            continue
        sig = signals_at_decision(row, ts)
        opps.append(
            Opportunity(
                opp_id=make_opp_id(mint, ts, era_id + "|detect"),
                era_id=era_id,
                mint=mint,
                symbol=row.get("symbol"),
                pair=row.get("pair"),
                detect_ts=ts,
                decision=DECISION_DETECTED,
                refuse_reason=None,
                paper_p=sig.get("paper_p"),
                signals_at_decision=sig,
                outcome_theoretical=_followup_theoretical(mint, ts, followups),
                missing=list(sig.get("missing") or []),
                risk_flags=["detect_only"],
                provenance={
                    "feature_set_version": feature_set_version,
                    "source_event": event_key(row),
                    "producer": "artemis_data.memory",
                },
            )
        )

    # Honesty: refused never gets outcome_exec
    for o in opps:
        if o.decision == DECISION_REFUSED and o.outcome_exec is not None:
            raise TemporalLeakError("refused opportunity cannot carry outcome_exec")
        if o.outcome_theoretical and o.outcome_theoretical.get("kind") == "executed":
            raise TemporalLeakError("theoretical labelled executed")

    stats = {
        "n_opportunities": len(opps),
        "n_refused": sum(1 for o in opps if o.decision == DECISION_REFUSED),
        "n_accepted": sum(1 for o in opps if o.decision == DECISION_ACCEPTED),
        "n_detected_only": sum(1 for o in opps if o.decision == DECISION_DETECTED),
        "n_unique_mints": len({o.mint for o in opps}),
        "n_with_exec_label": sum(1 for o in opps if o.outcome_exec and o.outcome_exec.get("label", {}).get("value_usd") is not None),
        "n_with_theoretical": sum(1 for o in opps if o.outcome_theoretical is not None),
        "quality": {
            "n_in": qrep.n_in,
            "n_ok": qrep.n_ok,
            "n_dup": qrep.n_dup,
            "n_quarantine": qrep.n_quarantine,
            "missing_rates": qrep.missing_rates,
        },
        "era_id": era_id,
        "feature_set_version": feature_set_version,
    }
    return opps, stats


def write_opportunities(path, opps: list[Opportunity]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for o in opps:
            handle.write(json.dumps(o.to_dict(), ensure_ascii=False) + "\n")
