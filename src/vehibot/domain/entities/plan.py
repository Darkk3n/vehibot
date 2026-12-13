from dataclasses import dataclass
from datetime import date

from vehibot.domain.entities._checks import check_version
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.ids import UserId, VehicleId
from vehibot.domain.value_objects.interval import MaintenanceInterval
from vehibot.domain.value_objects.measures import Kilometers


@dataclass(frozen=True, slots=True)
class MaintenancePlan:
    """A recurring maintenance for one vehicle; one plan per kind.

    The due point is computed from the last time it was done (see domain.services.maintenance).
    `last_notified_on` is `ultimo_aviso`: reminders are not resent within 7 days.
    """

    owner_id: UserId
    vehicle_id: VehicleId
    kind: MaintenanceKind
    interval: MaintenanceInterval
    last_done_on: date | None = None
    last_done_km: Kilometers | None = None
    last_notified_on: date | None = None
    version: int = 0

    def __post_init__(self) -> None:
        check_version(self.version)
