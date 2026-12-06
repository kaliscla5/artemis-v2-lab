"""ARTEMIS V2.4 — predictive intelligence LAB. No train claim. No PAPER/BASELINE write."""

from artemis_predict.collapse_labels import (
    DEFINITION as COLLAPSE_DEFINITION,
    classify_collapse,
    is_collapse_sol_m,
)
from artemis_predict.enr import estimate_enr
from artemis_predict.labels_p1 import label_extreme_loss, label_no_exit_route
from artemis_predict.model_registry import ModelCard, default_registry

__all__ = [
    "COLLAPSE_DEFINITION",
    "ModelCard",
    "classify_collapse",
    "default_registry",
    "estimate_enr",
    "is_collapse_sol_m",
    "label_extreme_loss",
    "label_no_exit_route",
]

REAL_ORDERS = "no"
PHASE9 = "forbidden"
TRAINING_ENABLED = False
