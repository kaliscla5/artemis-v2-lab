"""Classify quote failures. Reuses V2.1 quote_is_missing_route. No HTTP client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from artemis_fin.books import STALE_SEC, classify_quote, quote_is_missing_route

TEMPORARY_HTTP = {429, 500, 502, 503, 504}
SOL_MINT_MARK = "SOL"


class FakeHTTPError(Exception):
    """In-memory stand-in for requests.HTTPError. Never a real response."""

    def __init__(self, status: int, text: str = ""):
        self.response = type("Response", (), {"status_code": status})()
        super().__init__(text or str(status))


@dataclass(frozen=True)
class ClassifiedError:
    error_class: str  # temporary | missing_route | stale | incoherent | ok
    http_status: int | None
    retry: bool
    max_retries: int
    quote_status: str  # V2.1 classify_quote vocabulary


def _payload_exc(payload: Mapping[str, Any] | None) -> BaseException | None:
    if not payload:
        return None
    raw = payload.get("error")
    if isinstance(raw, BaseException):
        return raw
    kind = str(payload.get("kind") or "").lower()
    status = payload.get("http_status")
    if kind == "timeout" or (isinstance(raw, str) and "timeout" in raw.lower()):
        return TimeoutError("timeout")
    if kind in {"connection", "disconnect"}:
        return ConnectionError(kind)
    if status is not None:
        try:
            code = int(status)
        except (TypeError, ValueError):
            return None
        if code >= 400:
            return FakeHTTPError(code, str(payload.get("reason") or ""))
    return None


def is_timeout(payload: Mapping[str, Any] | None, exc: BaseException | None) -> bool:
    if payload and str(payload.get("kind") or "").lower() == "timeout":
        return True
    if isinstance(exc, TimeoutError):
        return True
    text = str(exc or "").lower()
    return "timeout" in text or "timed out" in text


def is_incoherent(payload: Mapping[str, Any] | None) -> bool:
    if not payload:
        return False
    mint = payload.get("outputMint")
    if mint not in (None, SOL_MINT_MARK):
        return True
    status = payload.get("http_status")
    if status in TEMPORARY_HTTP or status == 400:
        return False
    if payload.get("kind") in {"timeout", "connection", "disconnect"}:
        return False
    if payload.get("out_lamports") is None and payload.get("sol_m") is None:
        if status in {200, None} and payload.get("kind") not in {"timeout", "connection"}:
            if payload.get("http_status") == 200:
                return True
    return False


def classify_error(
    payload: Mapping[str, Any] | None,
    *,
    now: float,
    stale_sec: float = STALE_SEC,
) -> ClassifiedError:
    """Map a fixture payload to retry policy + V2.1 quote status."""
    if not payload:
        return ClassifiedError("incoherent", None, False, 0, "unpriced")
    exc = _payload_exc(payload)
    status = payload.get("http_status")
    try:
        status_i = int(status) if status is not None else None
    except (TypeError, ValueError):
        status_i = None

    mark = dict(payload)
    if exc is not None:
        mark["error"] = exc
    quote_status = classify_quote(mark, now, stale_sec=stale_sec)

    if is_timeout(payload, exc):
        return ClassifiedError("temporary", status_i, True, 1, "unpriced")
    if payload.get("kind") in {"connection", "disconnect"} or isinstance(exc, ConnectionError):
        return ClassifiedError("temporary", status_i, True, 2, "unpriced")
    if status_i in TEMPORARY_HTTP:
        return ClassifiedError("temporary", status_i, True, 2, "unpriced")
    if exc is not None and quote_is_missing_route(exc):
        return ClassifiedError("missing_route", status_i, False, 0, "unsellable")
    if status_i == 400:
        return ClassifiedError("missing_route", 400, False, 0, "unsellable")
    if is_incoherent(payload):
        return ClassifiedError("incoherent", status_i, False, 0, "unpriced")
    if quote_status == "stale":
        return ClassifiedError("stale", status_i, False, 0, "stale")
    if quote_status in {"ok", "partial", "unsellable"}:
        return ClassifiedError("ok", status_i, False, 0, quote_status)
    return ClassifiedError("incoherent", status_i, False, 0, quote_status)
