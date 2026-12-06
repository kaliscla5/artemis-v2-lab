"""Execution autopsy. Observed facts vs labelled counterfactuals. No live fills."""

from __future__ import annotations

from typing import Any, Mapping


class AutopsyHonestyError(ValueError):
    """A theoretical price was labelled as executed."""


def make_event(
    *,
    ts_sim: int,
    position_id: str,
    event: str,
    kind: str,
    **fields: Any,
) -> dict[str, Any]:
    row = {
        "ts_sim": ts_sim,
        "position_id": position_id,
        "event": event,
        "kind": kind,
    }
    for key, value in fields.items():
        if value is not None:
            row[key] = value
    return row


def assert_honest(events: list[Mapping[str, Any]]) -> None:
    """Refuse reports that present a theoretical price as executed."""
    for row in events:
        kind = row.get("kind")
        event = row.get("event")
        theoretical = any(
            row.get(key) is not None
            for key in (
                "theoretical_px",
                "gap_theoretical_vs_quoted",
                "counterfactual_sol_m",
                "missed_exit_hypothesis",
            )
        )
        if theoretical and kind == "executed":
            raise AutopsyHonestyError(
                f"theoretical field labelled executed at ts={row.get('ts_sim')} pos={row.get('position_id')}"
            )
        if kind == "executed" and event != "fill_sim":
            raise AutopsyHonestyError(f"kind=executed only allowed on fill_sim, got {event}")
        if event == "fill_sim" and kind == "executed" and row.get("out_lamports") is None:
            raise AutopsyHonestyError("executed fill_sim requires out_lamports")
        if row.get("gap_theoretical_vs_quoted") is not None and row.get("gap_kind") != "counterfactual":
            raise AutopsyHonestyError("gap_theoretical_vs_quoted must set gap_kind=counterfactual")
