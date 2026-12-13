from dataclasses import dataclass
from datetime import date

from vehibot.domain.entities._checks import clean_text
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.ids import EventId, UserId, VehicleId
from vehibot.domain.value_objects.measures import Kilometers, Money


@dataclass(frozen=True, slots=True)
class ServiceEvent:
    """Something that happened to a vehicle: a service, a repair, a purchase.

    `kind` is set when the event fulfils a maintenance plan, which then resets.
    Events are append-only.
    """

    event_id: EventId
    owner_id: UserId
    vehicle_id: VehicleId
    occurred_on: date
    description: str
    kind: MaintenanceKind | None = None
    odometer: Kilometers | None = None
    cost: Money | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "description", clean_text(self.description, "Description", max_len=200)
        )
