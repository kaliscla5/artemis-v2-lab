"""V24-T2 — feature availability report. Never invents missing values."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping


def _iter_jsonl(path: Path, *, limit: int | None = None) -> Iterable[dict[str, Any]]:
    n = 0
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                yield row
                n += 1
                if limit is not None and n >= limit:
                    return


def _has_non_null(row: Mapping[str, Any], *keys: str) -> bool:
    for k in keys:
        if row.get(k) is not None:
            return True
    return False


def scan_obs_events(path: Path) -> dict[str, Any]:
    n = 0
    by_event: Counter[str] = Counter()
    paper_p = 0
    m1_key = 0
    m1_non_null = 0
    mints: set[str] = set()
    for row in _iter_jsonl(path):
        n += 1
        ev = str(row.get("event") or "")
        by_event[ev] += 1
        mint = row.get("mint")
        if mint:
            mints.add(str(mint))
        if _has_non_null(row, "paper_p", "p"):
            paper_p += 1
        if "m1_volume_usd" in row:
            m1_key += 1
            if row.get("m1_volume_usd") is not None:
                m1_non_null += 1
    return {
        "path": str(path),
        "n_rows": n,
        "n_mints": len(mints),
        "by_event": dict(by_event),
        "paper_p_or_p_non_null": paper_p,
        "m1_volume_usd_key_present": m1_key,
        "m1_volume_usd_non_null": m1_non_null,
        "paper_p_available_on_events": paper_p > 0,
        "m1_volume_usable": m1_non_null > 0,
    }


def scan_midhold(path: Path) -> dict[str, Any]:
    n = 0
    impact_present = 0
    mints: set[str] = set()
    for row in _iter_jsonl(path):
        n += 1
        mint = row.get("mint")
        if mint:
            mints.add(str(mint))
        marks = row.get("marks") if isinstance(row.get("marks"), dict) else {}
        found = False
        for mark in marks.values():
            if not isinstance(mark, dict):
                continue
            if any(mark.get(k) is not None for k in ("impact_pct", "priceImpactPct", "impact")):
                found = True
                break
        if found or row.get("impact_pct") is not None:
            impact_present += 1
    return {
        "path": str(path),
        "n_rows": n,
        "n_mints": len(mints),
        "impact_field_present": impact_present,
        "impact_field_coverage": (impact_present / n) if n else None,
        "note": "n_rows != independent samples; cluster by mint",
    }


def scan_closed(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    closed = list(raw.get("closed") or [])
    with_p = 0
    with_out = 0
    for row in closed:
        edge = row.get("demo_edge") if isinstance(row.get("demo_edge"), dict) else {}
        if edge.get("p") is not None or row.get("paper_p") is not None:
            with_p += 1
        if row.get("out_lamports") is not None and row.get("cost_lamports") is not None:
            with_out += 1
    return {
        "path": str(path),
        "n_closed": len(closed),
        "demo_edge_p_present": with_p,
        "confirmed_fill_fields": with_out,
        "paper_p_source": "closed.demo_edge.p (accepted only)",
    }


def build_availability_report(corpus_dir: Path) -> dict[str, Any]:
    obs = corpus_dir / "obs_events.jsonl"
    mid = corpus_dir / "jupiter_midhold_marks.jsonl"
    closed = corpus_dir / "demo_closed_full.json"
    report: dict[str, Any] = {
        "corpus_dir": str(corpus_dir),
        "REAL_ORDERS": "no",
        "training": False,
        "obs_events": scan_obs_events(obs) if obs.is_file() else {"missing": True},
        "midhold": scan_midhold(mid) if mid.is_file() else {"missing": True},
        "closed": scan_closed(closed) if closed.is_file() else {"missing": True},
        "diagnoses": {
            "paper_p_absent_on_events": True,
            "m1_volume_usd_null": True,
            "impact_usable_on_midhold": True,
        },
    }
    if isinstance(report["obs_events"], dict) and not report["obs_events"].get("missing"):
        report["diagnoses"]["paper_p_absent_on_events"] = (
            report["obs_events"].get("paper_p_or_p_non_null", 0) == 0
        )
        report["diagnoses"]["m1_volume_usd_null"] = (
            report["obs_events"].get("m1_volume_usd_non_null", 0) == 0
        )
    if isinstance(report["midhold"], dict) and not report["midhold"].get("missing"):
        cov = report["midhold"].get("impact_field_coverage") or 0
        report["diagnoses"]["impact_usable_on_midhold"] = cov > 0.5
    return report
