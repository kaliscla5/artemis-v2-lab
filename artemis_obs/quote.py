"""Read-only sell quotes. No swap, no wallet, no order."""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlencode

QUOTE_URL = "https://lite-api.jup.ag/" + "swap/v1/quote"
SOL_MINT = "So11111111111111111111111111111111111111112"
NOTIONAL_USD = 10.0
COLLAPSE_RATIO = 0.05
DEFAULT_DECIMALS = 6


class QuoteStop(Exception):
    """HTTP 429 or network error — caller should back off, not spend the cap."""

    def __init__(self, status: int, retry_after: float | None = None, reason: str = "http_429"):
        super().__init__(f"http_{status}")
        self.status = status
        self.retry_after = retry_after
        self.reason = reason


def token_amount_raw(price_usd: float, decimals: int, notional_usd: float = NOTIONAL_USD) -> int | None:
    if price_usd <= 0 or decimals < 0 or decimals > 12:
        return None
    raw = int(notional_usd / price_usd * (10**decimals))
    if raw <= 0:
        return None
    return raw


def quote_url(input_mint: str, amount_raw: int) -> str:
    query = urlencode(
        {
            "inputMint": input_mint,
            "outputMint": SOL_MINT,
            "amount": str(int(amount_raw)),
            "slippageBps": "100",
        }
    )
    return f"{QUOTE_URL}?{query}"


def parse_quote(status: int, payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if status == 429:
        raise QuoteStop(status)
    if status >= 400 or not isinstance(payload, dict):
        return {"status": "unpriced", "out_amount": None, "http_status": status}
    out = payload.get("outAmount")
    try:
        out_i = int(out)
    except (TypeError, ValueError):
        return {"status": "unpriced", "out_amount": None, "http_status": status}
    if out_i < 0:
        return {"status": "unpriced", "out_amount": None, "http_status": status}
    return {"status": "ok", "out_amount": out_i, "http_status": status}


def label_horizon(out_t0: int | None, out_h: int | None) -> str:
    """collapse if the same token size returns <= 5% of the t0 SOL out. Never invent."""
    if out_t0 is None or out_h is None or out_t0 <= 0:
        return "unpriced"
    if (out_h / out_t0) <= COLLAPSE_RATIO:
        return "collapse"
    return "survivor"
