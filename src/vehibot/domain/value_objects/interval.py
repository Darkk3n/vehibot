from dataclasses import dataclass

from vehibot.domain.errors import DomainError
from vehibot.domain.value_objects.measures import Kilometers

MAX_MONTHS = 120


@dataclass(frozen=True, slots=True)
class MaintenanceInterval:
    """How often a maintenance is due: every `km`, every `months`, or whichever comes first."""

    km: Kilometers | None = None
    months: int | None = None

    def __post_init__(self) -> None:
        if self.km is None and self.months is None:
            raise DomainError("An interval needs km, months or both")
        if self.km is not None and self.km.value == 0:
            raise DomainError("Interval km must be greater than zero")
        if self.months is not None and not 1 <= self.months <= MAX_MONTHS:
            raise DomainError(f"Interval months must be between 1 and {MAX_MONTHS}")
