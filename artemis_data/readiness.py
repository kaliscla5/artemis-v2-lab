"""V2.4 predictive readiness report from LAB fixtures. No training."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from artemis_data.feature_store import build_feature_rows, temporal_split
from artemis_data.labels import KIND_CONFIRMED, KIND_PROXY, KIND_UNKNOWN, KIND_UNSELLABLE, label_from_closed
from artemis_data.liquidity import summarize_liquidity
from artemis_data.memory import build_opportunities
from artemis_data.registry import ENTRY_FEATURES, Y_USED_WINDOWS
from artemis_data.regime import summarize_regime

LAB = Path(r"E:\artémis\artemis-v2-lab")
SNAPSHOT = LAB / "fixtures" / "data" / "snapshot"


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        rows.append(json.loads(line))
    return rows


def build_readiness(*, era_id: str = "lab_snapshot_v23") -> dict[str, Any]:
    events = _load_jsonl(SNAPSHOT / "obs_events_sample.jsonl")
    midhold = _load_jsonl(SNAPSHOT / "jupiter_midhold_sample.jsonl")
    closed_snap = json.loads((SNAPSHOT / "demo_closed_snapshot.json").read_text(encoding="utf-8"))
    closed = list(closed_snap.get("closed") or [])
    combo = {}
    combo_path = SNAPSHOT / "ai_yield_combo_v1_meta.json"
    if combo_path.is_file():
        combo = json.loads(combo_path.read_text(encoding="utf-8"))

    opps, mem_stats = build_opportunities(events, era_id=era_id, closed_rows=closed)
    feat_rows = build_feature_rows(opps, era_id=era_id)
    split = temporal_split(feat_rows)
    liq = summarize_liquidity(midhold)
    regime = summarize_regime(events)

    label_kinds = {KIND_CONFIRMED: 0, KIND_PROXY: 0, KIND_UNSELLABLE: 0, KIND_UNKNOWN: 0}
    for row in closed:
        lab = label_from_closed({**row, "label_channel": "executed"})
        label_kinds[lab.kind] = label_kinds.get(lab.kind, 0) + 1

    # exploitable entry features: non-missing rate across feature rows
    miss = {f: 0 for f in ENTRY_FEATURES}
    for r in feat_rows:
        for f in ENTRY_FEATURES:
            if r.features.get(f) is None:
                miss[f] += 1
    n_f = max(len(feat_rows), 1)
    missing_rates = {f: round(miss[f] / n_f, 6) for f in ENTRY_FEATURES}
    exploitable_vars = [f for f, rate in missing_rates.items() if rate < 0.5]

    capabilities = {
        "rug_prediction": _cap(
            raw=len(midhold),
            unique=liq.get("n_unique_mints"),
            usable=sum(1 for o in opps if o.decision == "accepted"),
            labels=label_kinds.get(KIND_UNSELLABLE, 0) + sum(1 for c in closed if (c.get("sol_multiple") or 1) <= 0.05),
            missing=liq.get("sellable_frac_missing_rate"),
            feas="B",
            note="proxy via sol_m/sellable; Y81 on-chain rejected",
        ),
        "momentum_prediction": _cap(
            raw=sum(1 for e in events if e.get("event") == "detect"),
            unique=len({e.get("mint") for e in events if e.get("event") == "detect"}),
            usable=sum(1 for r in feat_rows if r.features.get("m5_buys") is not None),
            labels=sum(1 for o in opps if o.outcome_theoretical),
            missing=missing_rates.get("m5_buys"),
            feas="A/B",
            note="paper labels theoretical; exec n small",
        ),
        "opportunity_ranking": _cap(
            raw=len(feat_rows),
            unique=len({r.mint for r in feat_rows}),
            usable=sum(1 for r in feat_rows if r.features.get("paper_p") is not None),
            labels=mem_stats.get("n_with_exec_label", 0),
            missing=missing_rates.get("paper_p"),
            feas="C",
            note="Y74 ranking live rejected; underpowered",
        ),
        "expected_net_return": _cap(
            raw=len(closed),
            unique=len({c.get("mint") for c in closed}),
            usable=label_kinds.get(KIND_CONFIRMED, 0) + label_kinds.get(KIND_PROXY, 0),
            labels=label_kinds.get(KIND_CONFIRMED, 0),
            missing=None,
            feas="B",
            note="confirmed requires out_lamports",
        ),
        "exit_liquidity_prediction": _cap(
            raw=liq.get("n"),
            unique=liq.get("n_unique_mints"),
            usable=int((1 - (liq.get("sellable_frac_missing_rate") or 1)) * (liq.get("n") or 0)),
            labels=int((liq.get("unsellable_risk_rate") or 0) * (liq.get("n") or 0)),
            missing=liq.get("sellable_frac_missing_rate"),
            feas="A",
            note="hold-time only; impact_field_coverage≠mean impact",
        ),
        "market_regime_detection": _cap(
            raw=regime.get("n_events"),
            unique=regime.get("n_buckets"),
            usable=regime.get("n_buckets"),
            labels=None,
            missing=None,
            feas="A",
            note="descriptive only; not a filter",
        ),
    }

    return {
        "era_id": era_id,
        "snapshot": str(SNAPSHOT),
        "memory": mem_stats,
        "feature_rows": len(feat_rows),
        "split_counts": {k: len(v) for k, v in split.items()},
        "missing_rates_entry": missing_rates,
        "exploitable_entry_variables": exploitable_vars,
        "n_exploitable_entry_variables": len(exploitable_vars),
        "label_kinds_closed": label_kinds,
        "liquidity": liq,
        "regime_summary": {
            "n_events": regime.get("n_events"),
            "n_buckets": regime.get("n_buckets"),
            "biases": regime.get("biases"),
            "operational_filter": False,
        },
        "combo_meta_n": combo.get("n"),
        "combo_mean_sol_m": combo.get("mean_sol_m"),
        "y_windows_reused_not_independent_holdout": Y_USED_WINDOWS,
        "leak_risks": [
            "followup labels are counterfactual — must not enter features",
            "midhold after buy must not predict that buy",
            "Y1–Y81 windows reused = development only, not sealed holdout",
            "embargo_hours still null in APPROVALS — LEAK_UNCHECKED if required=False",
        ],
        "capabilities": capabilities,
        "trained_models": 0,
        "phase9": "forbidden",
        "REAL_ORDERS": "no",
    }


def _cap(**kwargs) -> dict[str, Any]:
    return kwargs


def write_readiness(path: Path | None = None) -> dict[str, Any]:
    payload = build_readiness()
    target = path or (LAB / "reports" / "v24_predictive_readiness.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
