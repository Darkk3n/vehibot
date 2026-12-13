from dataclasses import dataclass

from vehibot.domain.entities._checks import check_version, clean_text
from vehibot.domain.errors import DomainError
from vehibot.domain.value_objects.ids import UserId

DEFAULT_TIMEZONE = "America/Mexico_City"
MEXICO_TIMEZONES = frozenset(
    {
        "America/Mexico_City",
        "America/Cancun",
        "America/Merida",
        "America/Monterrey",
        "America/Matamoros",
        "America/Chihuahua",
        "America/Ciudad_Juarez",
        "America/Ojinaga",
        "America/Mazatlan",
        "America/Bahia_Banderas",
        "America/Hermosillo",
        "America/Tijuana",
    }
)


@dataclass(frozen=True, slots=True)
class Owner:
    """A registered user. The Telegram id is not part of the entity (see channel identity)."""

    user_id: UserId
    display_name: str
    timezone: str = DEFAULT_TIMEZONE
    version: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "display_name", clean_text(self.display_name, "Name", max_len=60))
        if self.timezone not in MEXICO_TIMEZONES:
            raise DomainError("Timezone must be one of Mexico's IANA zones")
        check_version(self.version)
