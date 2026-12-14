from dataclasses import dataclass
from datetime import date

from vehibot.domain.entities._checks import check_sealed, check_version, clean_text
from vehibot.domain.errors import DomainError
from vehibot.domain.value_objects.ids import UserId, VehicleId
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField


@dataclass(frozen=True, slots=True)
class InsurancePolicy:
    """One current policy per vehicle (póliza de seguro).

    `last_notified_on` is `ultimo_aviso` for its expiry reminder (not resent within 7 days).
    """

    owner_id: UserId
    vehicle_id: VehicleId
    insurer: str
    number: SealedValue
    starts_on: date
    expires_on: date
    last_notified_on: date | None = None
    version: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "insurer", clean_text(self.insurer, "Insurer", max_len=60))
        check_sealed(self.number, SensitiveField.POLICY_NUMBER)
        if self.expires_on <= self.starts_on:
            raise DomainError("The policy must expire after it starts")
        check_version(self.version)

    @property
    def due_on(self) -> date:
        return self.expires_on


@dataclass(frozen=True, slots=True)
class RegistrationCard:
    """Tarjeta de circulación. Some states issue it without an expiry date."""

    owner_id: UserId
    vehicle_id: VehicleId
    number: SealedValue
    issued_on: date | None = None
    expires_on: date | None = None
    last_notified_on: date | None = None
    version: int = 0

    def __post_init__(self) -> None:
        check_sealed(self.number, SensitiveField.REGISTRATION_NUMBER)
        if self.issued_on and self.expires_on and self.expires_on <= self.issued_on:
            raise DomainError("The registration card must expire after it is issued")
        check_version(self.version)

    @property
    def due_on(self) -> date | None:
        return self.expires_on
