"""REG-01 — versioned feature/label registry (lab machine-readable)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FEATURE_SET_VERSION = "v2.3.0-lab"

# Entry / sizing features (as_of detect). Midhold fields are HOLD-only — never entry predictors for that buy.
ENTRY_FEATURES = [
    "age_seconds",
    "liquidity_usd",
    "price_usd",
    "m5_volume_usd",
    "m5_buys",
    "m5_sells",
    "buy_sell_ratio",
    "m5_change_pct",
    "score",
    "m1_volume_usd",
    "lar",
    "sell_share",
    "paper_p",
]

HOLD_FEATURES = [
    "sol_m_mark",
    "sellable_frac",
    "impact_pct",
    "quote_status",
    "quote_age_s",
    "temp_fail_streak",
]

LABELS = [
    "confirmed_pnl_usd",
    "proxy_pnl_usd",
    "theoretical_ret",
    "executable_est_ret",
    "unsellable",
    "unknown_outcome",
]

Y_USED_WINDOWS = [
    "paper_antipump_pool_Y1_Y56",
    "path_marks_120_180",
    "live_fresh_closed_post_20261121",
    "combo_v1_post_wired_at",
]


def registry_dict() -> dict[str, Any]:
    return {
        "feature_set_version": FEATURE_SET_VERSION,
        "entry_features": ENTRY_FEATURES,
        "hold_features": HOLD_FEATURES,
        "labels": LABELS,
        "y_windows_reused_not_holdout": Y_USED_WINDOWS,
        "rules": {
            "hold_features_never_entry_for_same_buy": True,
            "theoretical_never_kind_executed": True,
            "missing_explicit": True,
        },
    }


def write_registry(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(registry_dict(), indent=2), encoding="utf-8")
    return path
