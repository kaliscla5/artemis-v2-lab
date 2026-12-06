"""Forward-only combo tracker. Does not rewrite historical rows. Lab paths only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from artemis_fin.books import confirmed_pnl_usd, pnl_proxy_usd
from artemis_fin.guard import assert_lab_write

DUST_THR = 0.15  # live tracker threshold — not changed in bot-pc


def trade_key(row: Mapping[str, Any], *, with_era: bool = False) -> str:
    sol = row.get("sol_multiple")
    if sol is None:
        sol = row.get("sol_m")
    try:
        sol_s = f"{float(sol or 0):.6f}"
    except (TypeError, ValueError):
        sol_s = "0.000000"
    parts = [
        str(row.get("mint") or ""),
        str(row.get("closed_at") if row.get("closed_at") is not None else row.get("ts") or ""),
        str(row.get("symbol") or row.get("sym") or ""),
        sol_s,
    ]
    if with_era:
        parts.append(str(row.get("era_id") or ""))
    return "|".join(parts)


def _legacy_seen(seen: set[str], row: Mapping[str, Any]) -> bool:
    four = trade_key(row, with_era=False)
    five = trade_key(row, with_era=True)
    return four in seen or five in seen


def append_fill(
    fills_path: Path,
    seen: set[str],
    row: Mapping[str, Any],
    *,
    dust_thr: float = DUST_THR,
) -> dict[str, Any] | None:
    """Append one new fill. Return the written row, or None if duplicate/legacy."""
    assert_lab_write(fills_path)
    if _legacy_seen(seen, row):
        return None
    sol = row.get("sol_multiple")
    if sol is None:
        sol = row.get("sol_m")
    try:
        sol_f = float(sol or 0)
    except (TypeError, ValueError):
        sol_f = 0.0
    size = row.get("size_usd")
    payload = dict(row)
    payload["sol_m"] = round(sol_f, 4)
    payload["dust"] = sol_f < float(dust_thr)
    proxy = None
    if size is not None:
        proxy = pnl_proxy_usd({"sol_multiple": sol_f, "size_usd": size})
        payload["pnl_proxy_usd"] = None if proxy is None else round(proxy, 2)
        payload["size_usd"] = size
    if "era_id" in row:
        payload["era_id"] = row["era_id"]
    conf = confirmed_pnl_usd(row)
    payload["pnl_confirmed_usd"] = None if conf is None else round(conf, 2)
    if row.get("quote_status") is not None:
        payload["quote_status"] = row["quote_status"]
    fills_path.parent.mkdir(parents=True, exist_ok=True)
    with fills_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
    if payload.get("era_id"):
        seen.add(trade_key(payload, with_era=True))
    else:
        seen.add(trade_key(payload, with_era=False))
    return payload
