"""FS-01 — simple as_of feature store. Variables ≠ labels. No training."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from artemis_data.leakage import TemporalLeakError, as_of_join, assert_feature_before_decision
from artemis_data.registry import ENTRY_FEATURES, FEATURE_SET_VERSION, HOLD_FEATURES, LABELS


@dataclass(frozen=True)
class FeatureRow:
    mint: str
    decision_ts: float
    era_id: str
    features: dict[str, Any]
    feature_available_ts: float
    missing: list[str]
    labels: dict[str, Any]
    meta: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mint": self.mint,
            "decision_ts": self.decision_ts,
            "era_id": self.era_id,
            "features": self.features,
            "feature_available_ts": self.feature_available_ts,
            "missing": self.missing,
            "labels": self.labels,
            "meta": self.meta,
            "feature_set_version": FEATURE_SET_VERSION,
        }


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def extract_entry_features(signals: Mapping[str, Any]) -> tuple[dict[str, Any], list[str], float]:
    avail = _f(signals.get("available_ts"))
    if avail is None:
        raise TemporalLeakError("signals missing available_ts")
    feats = {}
    missing = []
    for name in ENTRY_FEATURES:
        key = name
        if name == "lar":
            key = "lar"
        val = signals.get(key)
        if name == "paper_p":
            val = signals.get("paper_p")
        feats[name] = val
        if val is None:
            missing.append(name)
    return feats, missing, avail


def build_feature_rows(
    opportunities: Sequence[Mapping[str, Any]] | Sequence[Any],
    *,
    era_id: str,
    include_hold_as_label_side: bool = True,
) -> list[FeatureRow]:
    """Build entry feature rows. Hold midhold vars go to labels/meta only, never entry features for that buy."""
    rows: list[FeatureRow] = []
    for raw in opportunities:
        o = raw.to_dict() if hasattr(raw, "to_dict") else dict(raw)
        decision = o.get("decision")
        if decision not in {"accepted", "refused", "detected"}:
            continue
        mint = str(o.get("mint") or "")
        dts = _f(o.get("detect_ts"))
        if not mint or dts is None:
            continue
        sig = o.get("signals_at_decision") or {}
        feats, missing, avail = extract_entry_features(sig)
        assert_feature_before_decision(avail, dts, field="entry_features")
        labels: dict[str, Any] = {"channel": None, "values": {}}
        if o.get("outcome_exec"):
            labels["channel"] = "executed"
            lab = (o["outcome_exec"] or {}).get("label") or {}
            labels["values"]["confirmed_or_proxy"] = lab
        if o.get("outcome_theoretical"):
            labels["values"]["theoretical"] = o["outcome_theoretical"]
            labels.setdefault("kinds", []).append("theoretical")
        meta = {
            "decision": decision,
            "refuse_reason": o.get("refuse_reason"),
            "opp_id": o.get("opp_id"),
            "stake_usd": o.get("stake_usd"),
        }
        if include_hold_as_label_side and o.get("exit_liquidity"):
            # Explicitly NOT copied into features
            meta["hold_side_exit_liquidity"] = o["exit_liquidity"]
            for banned in HOLD_FEATURES:
                if banned in feats:
                    raise TemporalLeakError(f"hold feature {banned} leaked into entry features")
        rows.append(
            FeatureRow(
                mint=mint,
                decision_ts=dts,
                era_id=str(o.get("era_id") or era_id),
                features=feats,
                feature_available_ts=avail,
                missing=missing,
                labels=labels,
                meta=meta,
            )
        )
    return rows


def temporal_split(
    rows: Sequence[FeatureRow],
    *,
    train_frac: float = 0.6,
    val_frac: float = 0.2,
) -> dict[str, list[FeatureRow]]:
    ordered = sorted(rows, key=lambda r: (r.decision_ts, r.mint))
    n = len(ordered)
    i = int(n * train_frac)
    j = int(n * (train_frac + val_frac))
    train, val, test = ordered[:i], ordered[i:j], ordered[j:]
    if train and val:
        assert train[-1].decision_ts <= val[0].decision_ts
    if val and test:
        assert val[-1].decision_ts <= test[0].decision_ts
    return {"train": train, "val": val, "test": test}


def dataset_fingerprint(rows: Sequence[FeatureRow]) -> str:
    blob = json.dumps([r.to_dict() for r in rows], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def write_feature_store(path: Path, rows: Sequence[FeatureRow], split: Mapping[str, Sequence[FeatureRow]] | None = None) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for r in rows:
            handle.write(json.dumps(r.to_dict(), ensure_ascii=False) + "\n")
    meta = {
        "n_rows": len(rows),
        "fingerprint": dataset_fingerprint(rows),
        "feature_set_version": FEATURE_SET_VERSION,
        "entry_features": ENTRY_FEATURES,
        "labels_vocab": LABELS,
        "hold_features_excluded_from_entry": HOLD_FEATURES,
    }
    if split is not None:
        meta["split_counts"] = {k: len(v) for k, v in split.items()}
        meta["split_fingerprints"] = {k: dataset_fingerprint(list(v)) for k, v in split.items()}
    meta_path = path.with_suffix(path.suffix + ".meta.json")
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def assert_no_future_join_example() -> None:
    """Sanity helper used by tests."""
    decision_ts = 1000.0
    cands = [
        {"available_ts": 900, "value": 1},
        {"available_ts": 1100, "value": 99},
    ]
    got = as_of_join(decision_ts, cands)
    if got != 1:
        raise TemporalLeakError("as_of_join returned future value")
