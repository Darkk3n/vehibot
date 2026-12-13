"""Audit entries (AuditLog port): `USER#<userId>` / `AUDIT#<isoTimestamp>#<ulid>`, TTL 90 days.

Written under the owner's partition so they're read with the owner's other data. They hold the
action, the owner's internal id and non-sensitive details (field name, purpose); the table adds
source, requestId and createdBy. Never a decrypted value and never the Telegram id.
"""

from datetime import timedelta

from vehibot.application.ports.security import AuditEntry
from vehibot.application.ports.system import Clock, IdGenerator
from vehibot.infrastructure.dynamodb.table import TTL_ATTRIBUTE, DynamoTable, Key

AUDIT_TTL = timedelta(days=90)


class DynamoAuditLog:
    def __init__(self, table: DynamoTable, clock: Clock, ids: IdGenerator) -> None:
        self._table = table
        self._clock = clock
        self._ids = ids

    def record(self, entry: AuditEntry) -> None:
        now = self._clock.now()
        self._table.create(
            Key(f"USER#{entry.owner_id}", f"AUDIT#{now.isoformat()}#{self._ids.new_ulid()}"),
            {
                "entity": "audit",
                "action": entry.action,
                "userId": str(entry.owner_id),
                "details": dict(entry.details),
                TTL_ATTRIBUTE: int((now + AUDIT_TTL).timestamp()),
            },
            entry.ctx,
        )
