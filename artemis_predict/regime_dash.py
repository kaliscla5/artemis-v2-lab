"""V24-T5 — descriptive regime / opportunity-quality dashboard. NOT an ops filter."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from artemis_data.regime import summarize_regime


def opportunity_quality(
    events: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Descriptive rates. Distinguishes API degradation (429) from market quality."""
    n_detect = n_refuse = n_buy = n_429 = 0
    for row in events:
        ev = str(row.get("event") or "")
        if ev == "detect":
            n_detect += 1
        elif ev == "refuse":
            n_refuse += 1
        elif ev == "buy":
            n_buy += 1
        status = row.get("http_status") or row.get("status")
        if status == 429 or "429" in str(row.get("reason") or ""):
            n_429 += 1
    return {
        "n_detect": n_detect,
        "n_refuse": n_refuse,
        "n_buy": n_buy,
        "n_http_429_tagged": n_429,
        "refuse_rate": (n_refuse / n_detect) if n_detect else None,
        "buy_per_detect": (n_buy / n_detect) if n_detect else None,
        "api_degradation_share": (n_429 / max(1, n_detect + n_refuse)),
        "operational_filter": False,
        "note": "descriptive only — do not wire as gate",
    }


def build_regime_dashboard(
    events: list[Mapping[str, Any]],
    *,
    bucket_sec: float = 3600.0,
) -> dict[str, Any]:
    regime = summarize_regime(events, bucket_sec=bucket_sec)
    quality = opportunity_quality(events)
    return {
        "REAL_ORDERS": "no",
        "is_trading_filter": False,
        "regime": regime,
        "opportunity_quality": quality,
    }


def write_regime_dashboard(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(payload), indent=2), encoding="utf-8")
    return path
