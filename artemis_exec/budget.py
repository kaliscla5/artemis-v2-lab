"""Per-tick request tokens. SCAN saturation must not block MARK. No real GET."""

from __future__ import annotations

from dataclasses import dataclass

MARK_QUOTES = 8
SCAN_GETS = 1
OBS_GETS = 0


@dataclass
class FlowBudget:
    mark: int = MARK_QUOTES
    scan: int = SCAN_GETS
    obs: int = OBS_GETS
    mark_spent: int = 0
    scan_spent: int = 0
    obs_spent: int = 0
    scan_cooldown: int = 0

    def remaining(self, flow: str) -> int:
        if flow == "MARK":
            return max(0, self.mark - self.mark_spent)
        if flow == "SCAN":
            return max(0, self.scan - self.scan_spent)
        if flow == "OBS":
            return max(0, self.obs - self.obs_spent)
        raise ValueError(flow)

    def consume(self, flow: str) -> bool:
        if self.remaining(flow) <= 0:
            return False
        if flow == "MARK":
            self.mark_spent += 1
            return True
        if flow == "SCAN":
            if self.scan_cooldown > 0:
                return False
            self.scan_spent += 1
            return True
        if flow == "OBS":
            self.obs_spent += 1
            return True
        raise ValueError(flow)

    def note_scan_429(self, retry_after: int = 1) -> None:
        self.scan_cooldown = max(self.scan_cooldown, max(1, int(retry_after)))

    def tick_reset(self) -> None:
        self.mark_spent = 0
        self.scan_spent = 0
        self.obs_spent = 0
        if self.scan_cooldown > 0:
            self.scan_cooldown -= 1

    @property
    def quotes_spent(self) -> int:
        return self.mark_spent + self.scan_spent + self.obs_spent
