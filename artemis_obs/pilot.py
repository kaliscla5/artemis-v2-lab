"""24h observation pilot. Quotes only. Stops on cap, deadline, or exhausted backoffs.

Launch is manual. This module does not start itself.
A 429 or network error backs off and retries; it does not spend the cap.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Iterable, TextIO
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from artemis_exec.firewall import install as install_firewall
from artemis_exec.firewall import uninstall as uninstall_firewall
from artemis_obs.guard import write_text
from artemis_obs.quote import (
    NOTIONAL_USD,
    QuoteStop,
    label_horizon,
    parse_quote,
    quote_url,
    token_amount_raw,
)

LAB_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = LAB_ROOT / "observe" / "pilot24"
CAP_PER_DAY = 1212
HORIZON_15 = 15 * 60
HORIZON_60 = 60 * 60
# Lower rank is served first so follow-ups are not starved by new t0 quotes.
HORIZON_RANK = {"h60": 0, "h15": 1, "t0": 2}
QUOTES_PER_TOKEN = 3
BACKOFF_START_SEC = 30.0
BACKOFF_CAP_SEC = 600.0
# ~2 h of consecutive failures (30+60+... then 10 min repeats).
MAX_CONSECUTIVE_BACKOFFS = 16


HttpGet = Callable[[str], tuple[int, dict[str, Any] | None]]
Clock = Callable[[], float]


@dataclass
class PilotConfig:
    input_path: Path
    output_root: Path = DEFAULT_OUTPUT
    hours: float = 24.0
    cap: int = CAP_PER_DAY
    pause_file: Path | None = None
    min_gap_sec: float = 2.0
    quotes_per_hour: float = 0.0


@dataclass
class PilotState:
    started: float
    quotes: int = 0
    stopped: str | None = None
    seen: set[str] = field(default_factory=set)
    jobs: list[dict[str, Any]] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    offset: int = 0
    consecutive_fail: int = 0
    n_backoffs: int = 0


def _retry_after_seconds(headers: object) -> float | None:
    if headers is None:
        return None
    getter = getattr(headers, "get", None)
    raw = getter("Retry-After") if callable(getter) else None
    if raw is None and callable(getter):
        raw = getter("retry-after")
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return max(0.0, float(int(text)))
    except (TypeError, ValueError):
        pass
    try:
        when = parsedate_to_datetime(text)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


def _backoff_seconds(consecutive: int, retry_after: float | None) -> float:
    if retry_after is not None and retry_after > 0:
        return min(BACKOFF_CAP_SEC, float(retry_after))
    steps = max(1, int(consecutive))
    return min(BACKOFF_CAP_SEC, BACKOFF_START_SEC * (2 ** (steps - 1)))


def _raise_quote_stop(status: int, headers: object = None, reason: str = "http_429") -> None:
    raise QuoteStop(status, retry_after=_retry_after_seconds(headers), reason=reason)


def _default_http(url: str) -> tuple[int, dict[str, Any] | None]:
    request = Request(url, headers={"accept": "application/json"}, method="GET")
    try:
        with urlopen(request, timeout=20) as response:
            status = int(getattr(response, "status", 200))
            body = response.read().decode("utf-8", errors="replace")
            if status == 429:
                _raise_quote_stop(429, getattr(response, "headers", None))
    except QuoteStop:
        raise
    except HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code == 429:
            _raise_quote_stop(429, getattr(exc, "headers", None))
        return code, None
    except (URLError, TimeoutError, OSError) as exc:
        raise QuoteStop(0, retry_after=None, reason="network") from exc
    try:
        payload = json.loads(body) if body else None
    except json.JSONDecodeError:
        payload = None
    return status, payload if isinstance(payload, dict) else None


def _price(row: dict[str, Any]) -> float | None:
    for key in ("price_usd", "priceUsd", "entry_price"):
        raw = row.get(key)
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return None


def _decimals(row: dict[str, Any]) -> int:
    raw = row.get("decimals")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 6
    return value if 0 <= value <= 12 else 6


def _quote_interval(config: PilotConfig) -> float:
    gap = config.min_gap_sec
    if config.quotes_per_hour and config.quotes_per_hour > 0:
        gap = max(gap, 3600.0 / float(config.quotes_per_hour))
    return gap


def _started_job(slot: dict[str, Any]) -> bool:
    if slot.get("out_t0") is not None or slot.get("out_15") is not None or slot.get("out_60") is not None:
        return True
    return all(name != "t0" for name, _ in slot["due"])


def _reserved_followups(state: PilotState) -> int:
    reserved = 0
    for slot in state.jobs:
        if slot.get("amount_raw") is None:
            continue
        if _started_job(slot):
            reserved += sum(1 for name, _ in slot["due"] if name != "t0")
    return reserved


def _can_start_t0(state: PilotState, config: PilotConfig, now: float) -> bool:
    remaining = config.cap - state.quotes
    reserved = _reserved_followups(state)
    free = remaining - reserved
    if free <= 0:
        return False
    deadline = state.started + config.hours * 3600.0
    if now + HORIZON_60 > deadline:
        return False
    if free >= QUOTES_PER_TOKEN:
        return True
    # Cap too small for a full t0+h15+h60 triple: use leftover only if
    # no follow-ups are reserved (keeps cap=1 tests meaningful).
    return reserved == 0


def ingest(lines: Iterable[str], state: PilotState, now: float) -> None:
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict) or str(row.get("event") or "") != "detect":
            continue
        mint = str(row.get("mint") or "")
        ts = row.get("ts")
        if ts is None:
            ts = row.get("detect_ts")
        try:
            detect_ts = float(ts)
        except (TypeError, ValueError):
            continue
        if not mint or detect_ts + 1 < state.started:
            continue
        key = f"{mint}|{detect_ts:.3f}"
        if key in state.seen:
            continue
        state.seen.add(key)
        price = _price(row)
        decimals = _decimals(row)
        amount = token_amount_raw(price, decimals) if price is not None else None
        if amount is None:
            continue
        slot = {
            "mint": mint,
            "detect_ts": detect_ts,
            "amount_raw": amount,
            "decimals_assumed": row.get("decimals") is None,
            "out_t0": None,
            "out_15": None,
            "out_60": None,
            "due": [
                ("t0", now),
                ("h15", now + HORIZON_15),
                ("h60", now + HORIZON_60),
            ],
        }
        state.jobs.append(slot)


def _due_job(
    state: PilotState,
    now: float,
    config: PilotConfig | None = None,
) -> tuple[dict[str, Any], str] | None:
    best: tuple[int, float, int, dict[str, Any], str] | None = None
    for index, slot in enumerate(state.jobs):
        if slot.get("amount_raw") is None:
            continue
        pending = [(name, due) for name, due in slot["due"] if due <= now]
        if not pending:
            continue
        # Same token: always finish t0 before h15 before h60.
        stage_order = {"t0": 0, "h15": 1, "h60": 2}
        name, due = min(pending, key=lambda item: (stage_order.get(item[0], 9), item[1]))
        if name == "t0" and config is not None and not _can_start_t0(state, config, now):
            continue
        rank = HORIZON_RANK.get(name, 9)
        candidate = (rank, due, index, slot, name)
        if best is None or candidate[:3] < best[:3]:
            best = candidate
    if best is None:
        return None
    return best[3], best[4]


def _finish_slot(slot: dict[str, Any]) -> dict[str, Any]:
    return {
        "mint": slot["mint"],
        "detect_ts": slot["detect_ts"],
        "amount_raw": slot["amount_raw"],
        "decimals_assumed": slot["decimals_assumed"],
        "out_t0": slot["out_t0"],
        "out_15": slot["out_15"],
        "out_60": slot["out_60"],
        "label_15": label_horizon(slot["out_t0"], slot["out_15"]),
        "label_60": label_horizon(slot["out_t0"], slot["out_60"]),
        "notional_usd": NOTIONAL_USD,
        "edge_claim": False,
    }


def step(
    state: PilotState,
    config: PilotConfig,
    now: float,
    http: HttpGet,
) -> None:
    if state.stopped:
        return
    if state.quotes >= config.cap:
        state.stopped = "cap"
        return
    if config.pause_file is not None and config.pause_file.is_file():
        return
    picked = _due_job(state, now, config)
    if picked is None:
        return
    slot, name = picked
    status, payload = http(quote_url(slot["mint"], int(slot["amount_raw"])))
    parsed = parse_quote(status, payload)
    state.quotes += 1
    state.consecutive_fail = 0
    out = parsed["out_amount"] if parsed["status"] == "ok" else None
    if name == "t0":
        slot["out_t0"] = out
    elif name == "h15":
        slot["out_15"] = out
    else:
        slot["out_60"] = out
    slot["due"] = [(n, due) for n, due in slot["due"] if n != name]
    if not slot["due"]:
        state.rows.append(_finish_slot(slot))
        state.jobs.remove(slot)
    if state.quotes >= config.cap:
        state.stopped = "cap"


def report(state: PilotState, config: PilotConfig, ended: float) -> dict[str, Any]:
    labels_15 = [row["label_15"] for row in state.rows]
    labels_60 = [row["label_60"] for row in state.rows]
    return {
        "started": state.started,
        "ended": ended,
        "hours": config.hours,
        "quotes": state.quotes,
        "cap": config.cap,
        "quotes_per_hour": config.quotes_per_hour,
        "stopped": state.stopped or "deadline",
        "n_labeled": len(state.rows),
        "n_open_jobs": len(state.jobs),
        "n_backoffs": state.n_backoffs,
        "label_15": {name: labels_15.count(name) for name in ("collapse", "survivor", "unpriced")},
        "label_60": {name: labels_60.count(name) for name in ("collapse", "survivor", "unpriced")},
        "notional_usd": NOTIONAL_USD,
        "edge_claim": False,
        "REAL_ORDERS": "no",
        "phase9": "forbidden",
    }


def run_pilot(
    config: PilotConfig,
    *,
    clock: Clock = time.time,
    http: HttpGet = _default_http,
    sleep: Callable[[float], None] = time.sleep,
    input_lines: Iterable[str] | None = None,
) -> dict[str, Any]:
    install_firewall()
    config.output_root.mkdir(parents=True, exist_ok=True)
    started = clock()
    state = PilotState(started=started)
    deadline = started + config.hours * 3600.0
    last_quote: float | None = None
    handle: TextIO | None = None
    try:
        if input_lines is None:
            handle = config.input_path.open("r", encoding="utf-8", errors="replace")
            handle.seek(0, 2)
        while clock() < deadline and not state.stopped:
            if input_lines is not None:
                ingest(input_lines, state, clock())
                input_lines = []
            elif handle is not None:
                ingest(handle.readlines(), state, clock())
            quoted = False
            backed_off = False
            interval = _quote_interval(config)
            try:
                if last_quote is None or clock() - last_quote >= interval:
                    before = state.quotes
                    step(state, config, clock(), http)
                    if state.quotes > before:
                        last_quote = clock()
                        quoted = True
            except QuoteStop as exc:
                state.consecutive_fail += 1
                state.n_backoffs += 1
                wait = _backoff_seconds(state.consecutive_fail, getattr(exc, "retry_after", None))
                reason = getattr(exc, "reason", None) or f"http_{getattr(exc, 'status', 429)}"
                print(
                    f"pilot backoff #{state.consecutive_fail} wait={wait:.0f}s reason={reason}",
                    file=sys.stderr,
                    flush=True,
                )
                if state.consecutive_fail >= MAX_CONSECUTIVE_BACKOFFS:
                    state.stopped = "http_429"
                    break
                sleep(wait)
                backed_off = True
                if input_lines is not None and clock() >= deadline:
                    break
                continue
            if input_lines is not None and not state.jobs and state.quotes:
                break
            if input_lines is None:
                wait = interval - (clock() - last_quote) if last_quote is not None else 1.0
                if wait <= 0:
                    wait = min(1.0, interval)
                sleep(min(wait, interval, 1.0) if interval > 0 else 1.0)
            else:
                # tests: do not spin when pacing blocks or nothing is due
                if not quoted and not backed_off:
                    if not any(due <= clock() for slot in state.jobs for _, due in slot["due"]):
                        break
                    break
        for slot in list(state.jobs):
            if slot["out_t0"] is not None or slot["out_15"] is not None or slot["out_60"] is not None:
                state.rows.append(_finish_slot(slot))
        payload = report(state, config, clock())
        text = json.dumps({"summary": payload, "rows": state.rows}, indent=2)
        write_text(config.output_root / "report.json", text, config.output_root)
        write_text(
            config.output_root / "REPORT.md",
            "\n".join(
                [
                    "# Pilote observation 24 h",
                    f"- stopped: {payload['stopped']}",
                    f"- quotes: {payload['quotes']} / {payload['cap']}",
                    f"- quotes_per_hour: {payload['quotes_per_hour']}",
                    f"- labeled: {payload['n_labeled']}",
                    f"- backoffs: {payload['n_backoffs']}",
                    f"- label_15: {payload['label_15']}",
                    f"- label_60: {payload['label_60']}",
                    "- edge_claim: false",
                    "- REAL_ORDERS: no",
                ]
            )
            + "\n",
            config.output_root,
        )
        return payload
    finally:
        if handle is not None:
            handle.close()
        uninstall_firewall()


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Observation pilot (quotes only)")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--cap", type=int, default=CAP_PER_DAY)
    parser.add_argument("--quotes-per-hour", type=float, default=None)
    parser.add_argument("--pause-file", type=Path, default=None)
    args = parser.parse_args(argv)
    quotes_per_hour = args.quotes_per_hour
    if quotes_per_hour is None:
        quotes_per_hour = (args.cap / args.hours) if args.hours else 0.0
    payload = run_pilot(
        PilotConfig(
            input_path=args.input,
            output_root=args.output,
            hours=args.hours,
            cap=args.cap,
            pause_file=args.pause_file,
            quotes_per_hour=quotes_per_hour,
        )
    )
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
