"""Small value types shared by the runner and the lane handlers."""
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class Done:
    status: str  # AcquisitionTask.Status value: succeeded / cached / skipped
    detail: str = ""


@dataclass
class Wait:
    seconds: int
    detail: str = ""


class StopTask(Exception):
    """A non-retryable failure decided by a handler (not a provider error)."""


@dataclass
class CostTally:
    """Adds up estimated costs from IntegrationRequest / AIRequest rows. Unknown stays unknown."""
    total: Decimal = Decimal("0")
    unknown: bool = False
    calls: int = 0
    notes: list = field(default_factory=list)

    def add(self, amount):
        self.calls += 1
        if amount is None:
            self.unknown = True
        else:
            self.total += Decimal(str(amount))

    def add_log(self, log):
        self.add(getattr(log, "estimated_cost_usd", None))

    def apply(self, task):
        if self.calls == 0:
            return
        task.estimated_cost_usd = (task.estimated_cost_usd or Decimal("0")) + self.total
        task.cost_unknown = task.cost_unknown or self.unknown
