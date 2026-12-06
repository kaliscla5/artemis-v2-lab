"""DQ-01 — schema / clock / dedup / quarantine. No network."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping


@dataclass
class QualityIssue:
    code: str
    message: str
    row_id: str | None = None


@dataclass
class QualityReport:
    n_in: int = 0
    n_ok: int = 0
    n_dup: int = 0
    n_quarantine: int = 0
    issues: list[QualityIssue] = field(default_factory=list)
    missing_rates: dict[str, float] = field(default_factory=dict)


def event_key(row: Mapping[str, Any]) -> str:
    mint = str(row.get("mint") or "")
    ts = row.get("ts") if row.get("ts") is not None else row.get("detect_ts")
    ev = str(row.get("event") or row.get("decision") or "")
    return f"{mint}|{ts}|{ev}"


def dedup_events(rows: Iterable[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    n_dup = 0
    for row in rows:
        key = event_key(row)
        if key in seen:
            n_dup += 1
            continue
        seen.add(key)
        out.append(dict(row))
    return out, n_dup


def validate_timestamps(row: Mapping[str, Any]) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    rid = event_key(row)
    opened = row.get("opened_at")
    closed = row.get("closed_at")
    detect = row.get("detect_ts") or row.get("ts")
    try:
        if opened is not None and closed is not None and float(closed) < float(opened):
            issues.append(QualityIssue("bad_clock", "closed_at < opened_at", rid))
    except (TypeError, ValueError):
        issues.append(QualityIssue("bad_clock", "unreadable opened/closed", rid))
    try:
        if detect is not None and closed is not None and float(closed) < float(detect):
            issues.append(QualityIssue("bad_clock", "closed_at < detect_ts", rid))
    except (TypeError, ValueError):
        pass
    return issues


def missing_rates(rows: SequenceLike, fields: list[str]) -> dict[str, float]:
    n = 0
    miss = {f: 0 for f in fields}
    for row in rows:
        n += 1
        for f in fields:
            if row.get(f) is None:
                miss[f] += 1
    if n == 0:
        return {f: 0.0 for f in fields}
    return {f: miss[f] / n for f in fields}


# typing without importing Sequence from typing for Mapping iteration
SequenceLike = Iterable[Mapping[str, Any]]


def audit_rows(
    rows: Iterable[Mapping[str, Any]],
    *,
    required_fields: list[str] | None = None,
) -> tuple[list[dict[str, Any]], QualityReport]:
    report = QualityReport()
    cleaned, n_dup = dedup_events(rows)
    report.n_dup = n_dup
    report.n_in = len(cleaned) + n_dup
    ok: list[dict[str, Any]] = []
    fields = required_fields or ["mint", "ts"]
    for row in cleaned:
        issues = validate_timestamps(row)
        for f in fields:
            if row.get(f) is None and row.get("detect_ts") is None and f == "ts":
                if row.get("detect_ts") is None and row.get("ts") is None:
                    issues.append(QualityIssue("missing", f"missing {f}", event_key(row)))
            elif f != "ts" and row.get(f) is None:
                # soft — tracked in missing_rates, not quarantine unless mint
                if f == "mint":
                    issues.append(QualityIssue("missing", "missing mint", event_key(row)))
        hard = [i for i in issues if i.code in {"bad_clock"} or (i.code == "missing" and "mint" in i.message)]
        report.issues.extend(issues)
        if hard:
            report.n_quarantine += 1
            continue
        ok.append(row)
        report.n_ok += 1
    report.missing_rates = missing_rates(ok, ["liquidity_usd", "price_usd", "m5_buys", "m5_sells", "m5_volume_usd", "age_seconds", "score", "holder_share"])
    return ok, report


def http_status_class(status: int | None) -> str:
    if status is None:
        return "unknown"
    if status == 429:
        return "rate_limited"
    if status in {500, 502, 503, 504}:
        return "temporary"
    if status == 400:
        return "missing_route"
    if 200 <= status < 300:
        return "ok"
    return "other"
