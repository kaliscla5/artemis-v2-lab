"""Ères démo — marqueurs disque (pas de reconstitution historique)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DEFAULT_FRESH_BACKUP = "demo_state_before_fresh_20261121-170638.json"


@dataclass(frozen=True)
class EraConfig:
    fresh_backup_name: str = DEFAULT_FRESH_BACKUP
    label: str = "post_fresh_20261121"

    def backup_path(self, logs_dir: Path) -> Path:
        return logs_dir / self.fresh_backup_name


def era_disclaimer(closed_has_ts: bool) -> str:
    if closed_has_ts:
        return "Filtrage ère possible si timestamps close approuvés."
    return (
        "NON DÉMONTRABLE : closed sans `close_ts` — rapport = **lifetime** ; "
        f"marqueur ère fresh = backup `{DEFAULT_FRESH_BACKUP}` (existence seulement)."
    )