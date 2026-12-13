from datetime import date, datetime
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime:
        """Timezone-aware UTC."""
        ...

    def today(self, timezone: str = "America/Mexico_City") -> date:
        """The calendar date for the user (due dates and reminders are local dates)."""
        ...


class IdGenerator(Protocol):
    def new_ulid(self) -> str: ...


class AppLogger(Protocol):
    """Structured logging for use cases (Powertools in infrastructure).

    Pass fields as keywords: action, userId, source, requestId, updateId, durationMs.
    Never pass plates, VINs, policy numbers, tokens or full user messages.
    """

    def debug(self, message: str, **fields: object) -> None: ...

    def info(self, message: str, **fields: object) -> None: ...

    def warning(self, message: str, **fields: object) -> None: ...

    def error(self, message: str, **fields: object) -> None: ...
