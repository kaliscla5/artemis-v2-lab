"""Derived collapse exit labels (V2.4). Never mutate source logs.

Definition (unique, documented):
  COLLAPSE_SOL_M_THR = 0.05
  A closed trade is a collapse iff float(sol_multiple) <= 0.05
  (0.0 is a valid value; do not use `x or default`).

Subtypes (mutually exclusive, derived from midhold ticks in [open, close]):
  collapse_at_entry — first midhold tick in window already <= 0.05,
                      OR no midhold and hold_sec <= AT_ENTRY_HOLD_SEC
  collapse_gap      — adjacent ticks: prev > HARD_STOP(0.65) and curr <= 0.05,
                      with zero ticks in (0.05, 0.65]
  collapse_slide    — at least one tick with 0.05 < sol_m <= 0.65 before close
  collapse_no_mark  — collapse but no usable midhold ticks (and not at-entry)

Source rows are never written back. Labels are derived views only.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable, Mapping, Sequence

from artemis_exec.exit_rules import HARD_STOP, MIDHOLD_DUST_SOL_M

COLLAPSE_SOL_M_THR = MIDHOLD_DUST_SOL_M  # 0.05
AT_ENTRY_HOLD_SEC = 8.0

LABEL_COLLAPSE_GAP = "collapse_gap"
LABEL_COLLAPSE_SLIDE = "collapse_slide"
LABEL_COLLAPSE_NO_MARK = "collapse_no_mark"
LABEL_COLLAPSE_AT_ENTRY = "collapse_at_entry"
LABEL_NOT_COLLAPSE = "not_collapse"
LABEL_UNKNOWN = "collapse_unknown"

DEFINITION = {
    "collapse_sol_m_thr": COLLAPSE_SOL_M_THR,
    "hard_stop_for_gap_rule": HARD_STOP,
    "at_entry_hold_sec": AT_ENTRY_HOLD_SEC,
    "gap_rule": "prev_sol_m > HARD_STOP and curr_sol_m <= COLLAPSE_SOL_M_THR with no tick in (thr, HARD_STOP]",
    "source_mutation": False,
}


@dataclass
class CollapseLabel:
    kind: str
    is_collapse: bool
    mint: str | None
    evidence: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _f(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def is_collapse_sol_m(sol_multiple: Any) -> bool:
    sm = _f(sol_multiple)
    if sm is None:
        return False
    return sm <= COLLAPSE_SOL_M_THR


def extract_midhold_sol_ticks(
    midhold_rows: Sequence[Mapping[str, Any]],
    *,
    opened_at: float,
    closed_at: float,
) -> list[dict[str, float]]:
    """Return [{ts, sol_m}] sorted, marks key preference 1 / 1.0 / 0.5."""
    out: list[dict[str, float]] = []
    for row in midhold_rows:
        ts = _f(row.get("ts"))
        if ts is None or ts < opened_at - 1.0 or ts > closed_at + 2.0:
            continue
        marks = row.get("marks") if isinstance(row.get("marks"), dict) else {}
        sol = None
        for key in ("1", "1.0", "0.5"):
            mk = marks.get(key)
            if isinstance(mk, dict) and mk.get("sol_m") is not None:
                sol = _f(mk.get("sol_m"))
                break
        if sol is None:
            sol = _f(row.get("sol_multiple"))
        if sol is None:
            continue
        out.append({"ts": ts, "sol_m": sol})
    out.sort(key=lambda x: x["ts"])
    return out


def classify_collapse(
    closed_row: Mapping[str, Any],
    midhold_rows: Sequence[Mapping[str, Any]] | None = None,
) -> CollapseLabel:
    """Derive collapse subtype. Does not modify closed_row / midhold sources."""
    mint = str(closed_row.get("mint") or "") or None
    if not is_collapse_sol_m(closed_row.get("sol_multiple")):
        return CollapseLabel(LABEL_NOT_COLLAPSE, False, mint, ["sol_m_above_thr"])

    opened = _f(closed_row.get("opened_at"))
    closed_at = _f(closed_row.get("closed_at"))
    if opened is None or closed_at is None:
        return CollapseLabel(LABEL_UNKNOWN, True, mint, ["missing_open_or_close_ts"])

    hold = closed_at - opened
    ticks = extract_midhold_sol_ticks(midhold_rows or [], opened_at=opened, closed_at=closed_at)

    if not ticks:
        if hold <= AT_ENTRY_HOLD_SEC:
            return CollapseLabel(
                LABEL_COLLAPSE_AT_ENTRY,
                True,
                mint,
                [f"no_midhold_hold_sec={hold:.3f}<={AT_ENTRY_HOLD_SEC}"],
            )
        return CollapseLabel(LABEL_COLLAPSE_NO_MARK, True, mint, [f"no_midhold_hold_sec={hold:.3f}"])

    band = [t for t in ticks if COLLAPSE_SOL_M_THR < t["sol_m"] <= HARD_STOP]
    if band:
        return CollapseLabel(
            LABEL_COLLAPSE_SLIDE,
            True,
            mint,
            [f"n_band_ticks={len(band)}", f"first_band_sol_m={band[0]['sol_m']}"],
        )

    if ticks[0]["sol_m"] <= COLLAPSE_SOL_M_THR:
        return CollapseLabel(
            LABEL_COLLAPSE_AT_ENTRY,
            True,
            mint,
            [f"first_tick_sol_m={ticks[0]['sol_m']}", f"first_tick_dt={ticks[0]['ts'] - opened:.3f}"],
        )

    for prev, curr in zip(ticks, ticks[1:]):
        if prev["sol_m"] > HARD_STOP and curr["sol_m"] <= COLLAPSE_SOL_M_THR:
            return CollapseLabel(
                LABEL_COLLAPSE_GAP,
                True,
                mint,
                [
                    f"prev_sol_m={prev['sol_m']}",
                    f"curr_sol_m={curr['sol_m']}",
                    f"dt={curr['ts'] - prev['ts']:.3f}",
                ],
            )

    # Collapse with ticks but neither slide nor classic adjacent gap (sparse)
    return CollapseLabel(
        LABEL_COLLAPSE_GAP,
        True,
        mint,
        ["sparse_or_terminal_dust", f"last_sol_m={ticks[-1]['sol_m']}"],
    )


def label_closed_collapses(
    closed: Iterable[Mapping[str, Any]],
    midhold_by_mint: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    midhold_by_mint = midhold_by_mint or {}
    out: list[dict[str, Any]] = []
    for row in closed:
        mint = str(row.get("mint") or "")
        lab = classify_collapse(row, midhold_by_mint.get(mint) or [])
        out.append({"mint": mint, "symbol": row.get("symbol"), **lab.to_dict()})
    return out
