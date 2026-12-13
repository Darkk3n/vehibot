"""Clock and IdGenerator for Lambda. Standard library only."""

import os
import time
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self, timezone: str = "America/Mexico_City") -> date:
        return datetime.now(ZoneInfo(timezone)).date()


class UlidGenerator:
    """48-bit millisecond timestamp + 80 random bits, Crockford base32 (26 chars)."""

    def new_ulid(self) -> str:
        value = (time.time_ns() // 1_000_000) << 80 | int.from_bytes(os.urandom(10), "big")
        chars = []
        for _ in range(26):
            value, index = divmod(value, 32)
            chars.append(_CROCKFORD[index])
        return "".join(reversed(chars))
