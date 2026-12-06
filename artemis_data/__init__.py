"""ARTEMIS V2.3 lab — data intelligence. No bot-pc writes. No network. No training."""

from artemis_data.labels import FinancialLabel, label_from_closed
from artemis_data.memory import Opportunity, build_opportunities

__all__ = [
    "FinancialLabel",
    "Opportunity",
    "build_opportunities",
    "label_from_closed",
]
