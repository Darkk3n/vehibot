import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date

from vehibot.domain.entities._checks import check_sealed, check_version, clean_text
from vehibot.domain.errors import DomainError
from vehibot.domain.value_objects.ids import UserId, VehicleId
from vehibot.domain.value_objects.measures import Kilometers
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField

MIN_YEAR = 1950
MAX_YEAR = 2100


def alias_key(alias: str) -> str:
    """Case- and accent-insensitive form used to find a vehicle by the alias a user typed."""
    decomposed = unicodedata.normalize("NFKD", " ".join(alias.split()))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


@dataclass(frozen=True, slots=True)
class Vehicle:
    vehicle_id: VehicleId
    owner_id: UserId
    alias: str
    make: str
    model: str
    year: int
    odometer: Kilometers
    odometer_updated_on: date | None = None
    plate: SealedValue | None = None
    vin: SealedValue | None = None
    vin_last4: str | None = None
    version: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "alias", clean_text(self.alias, "Alias", max_len=30))
        object.__setattr__(self, "make", clean_text(self.make, "Make", max_len=40))
        object.__setattr__(self, "model", clean_text(self.model, "Model", max_len=40))
        if not MIN_YEAR <= self.year <= MAX_YEAR:
            raise DomainError(f"Year must be between {MIN_YEAR} and {MAX_YEAR}")
        check_sealed(self.plate, SensitiveField.PLATE)
        check_sealed(self.vin, SensitiveField.VIN)
        if (self.vin is None) != (self.vin_last4 is None):
            raise DomainError("VIN and its last 4 characters go together")
        if self.vin_last4 is not None and not re.fullmatch(r"[A-HJ-NPR-Z0-9]{4}", self.vin_last4):
            raise DomainError("vin_last4 must be the last 4 characters of a valid VIN")
        check_version(self.version)

    @property
    def alias_key(self) -> str:
        return alias_key(self.alias)

    def with_odometer(self, reading: Kilometers, on: date) -> "Vehicle":
        """New odometer reading. It can't go backwards."""
        if reading < self.odometer:
            raise DomainError("The odometer can't go backwards")
        return replace(self, odometer=reading, odometer_updated_on=on)
