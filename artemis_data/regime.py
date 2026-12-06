"""REGIME-01 — descriptive offline market regimes. NOT a trading filter."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def summarize_regime(
    events: Iterable[Mapping[str, Any]],
    *,
    bucket_sec: float = 3600.0,
) -> dict[str, Any]:
    """Hourly descriptive stats. Explicitly non-operational."""
    buckets: dict[int, dict[str, Any]] = defaultdict(lambda: {
        "detect": 0,
        "refuse": 0,
        "buy": 0,
        "close": 0,
        "followup": 0,
        "http_429": 0,
        "liqs": [],
        "vols": [],
        "unsellable_close": 0,
    })
    n = 0
    for row in events:
        n += 1
        ts = _f(row.get("ts") or row.get("detect_ts"))
        if ts is None:
            continue
        b = int(ts // bucket_sec)
        ev = str(row.get("event") or "")
        if ev in buckets[b]:
            buckets[b][ev] += 1
        status = row.get("http_status") or row.get("status")
        if status == 429 or str(row.get("reason") or "").find("429") >= 0:
            buckets[b]["http_429"] += 1
        liq = _f(row.get("liquidity_usd") if row.get("liquidity_usd") is not None else row.get("liquidity"))
        if liq is not None:
            buckets[b]["liqs"].append(liq)
        vol = _f(row.get("m5_volume_usd") if row.get("m5_volume_usd") is not None else row.get("m5_volume"))
        if vol is not None:
            buckets[b]["vols"].append(vol)
        if ev == "close":
            sol_m = _f(row.get("sol_multiple"))
            if sol_m is not None and sol_m <= 0.05:
                buckets[b]["unsellable_close"] += 1

    series = []
    for b in sorted(buckets):
        row = buckets[b]
        liqs = row["liqs"]
        vols = row["vols"]
        series.append({
            "bucket_start": b * bucket_sec,
            "detect": row["detect"],
            "refuse": row["refuse"],
            "buy": row["buy"],
            "close": row["close"],
            "followup": row["followup"],
            "http_429": row["http_429"],
            "liq_p50": sorted(liqs)[len(liqs) // 2] if liqs else None,
            "vol_p50": sorted(vols)[len(vols) // 2] if vols else None,
            "unsellable_close": row["unsellable_close"],
            "refuse_rate": (row["refuse"] / row["detect"]) if row["detect"] else None,
        })

    return {
        "n_events": n,
        "n_buckets": len(series),
        "bucket_sec": bucket_sec,
        "series": series,
        "biases": [
            "coverage depends on Gecko page1 / cooldown / DEMO_OBS_FOLLOWUPS",
            "http_429 under-counted if not stamped on event rows",
            "unsellable_close is a sol_m<=0.05 proxy — not a confirmed route death",
            "NOT a live trading filter",
        ],
        "operational_filter": False,
    }
