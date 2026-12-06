"""Re-export V2.4 collapse labels from artemis_data (single definition)."""

from artemis_data.collapse_labels import (  # noqa: F401
    AT_ENTRY_HOLD_SEC,
    COLLAPSE_SOL_M_THR,
    DEFINITION,
    LABEL_COLLAPSE_AT_ENTRY,
    LABEL_COLLAPSE_GAP,
    LABEL_COLLAPSE_NO_MARK,
    LABEL_COLLAPSE_SLIDE,
    LABEL_NOT_COLLAPSE,
    LABEL_UNKNOWN,
    CollapseLabel,
    classify_collapse,
    extract_midhold_sol_ticks,
    is_collapse_sol_m,
    label_closed_collapses,
)

__all__ = [
    "AT_ENTRY_HOLD_SEC",
    "COLLAPSE_SOL_M_THR",
    "DEFINITION",
    "LABEL_COLLAPSE_AT_ENTRY",
    "LABEL_COLLAPSE_GAP",
    "LABEL_COLLAPSE_NO_MARK",
    "LABEL_COLLAPSE_SLIDE",
    "LABEL_NOT_COLLAPSE",
    "LABEL_UNKNOWN",
    "CollapseLabel",
    "classify_collapse",
    "extract_midhold_sol_ticks",
    "is_collapse_sol_m",
    "label_closed_collapses",
]
