"""Webhook dedupe: `UPDATE#<updateId>` / `DEDUPE`, TTL 24 h.

Telegram retries an update until it gets a 2xx. The webhook claims the update before
enqueueing it. If enqueueing fails it marks the claim `failed`, so Telegram's retry can claim
it again. The webhook role may only PutItem on `UPDATE#*`, so both steps are conditional puts.
"""

from datetime import timedelta

from vehibot.application.errors import AlreadyExistsError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.system import Clock
from vehibot.infrastructure.dynamodb.table import TTL_ATTRIBUTE, DynamoTable, Key

DEDUPE_TTL = timedelta(hours=24)
QUEUED = "queued"
FAILED = "failed"


class UpdateDeduper:
    def __init__(self, table: DynamoTable, clock: Clock) -> None:
        self._table = table
        self._clock = clock

    def _put(self, update_id: int, status: str, replace_status: str, ctx: RequestContext) -> bool:
        try:
            self._table.create(
                Key(f"UPDATE#{update_id}", "DEDUPE"),
                {
                    "entity": "update_dedupe",
                    "status": status,
                    TTL_ATTRIBUTE: int((self._clock.now() + DEDUPE_TTL).timestamp()),
                },
                ctx,
                replace_if={"status": replace_status},
            )
        except AlreadyExistsError:
            return False
        return True

    def claim(self, update_id: int, ctx: RequestContext) -> bool:
        """True the first time (or after a failed enqueue); False for a duplicate."""
        return self._put(update_id, QUEUED, FAILED, ctx)

    def mark_failed(self, update_id: int, ctx: RequestContext) -> None:
        self._put(update_id, FAILED, QUEUED, ctx)


class EngineClaim:
    """`UPDATE#<updateId>` / `ENGINE`: the engine runs each update at most once, even when SQS
    redelivers it after a timeout (the first run may already have saved data)."""

    def __init__(self, table: DynamoTable, clock: Clock) -> None:
        self._table = table
        self._clock = clock

    def first_time(self, update_id: int, ctx: RequestContext) -> bool:
        try:
            self._table.create(
                Key(f"UPDATE#{update_id}", "ENGINE"),
                {
                    "entity": "update_engine",
                    TTL_ATTRIBUTE: int((self._clock.now() + DEDUPE_TTL).timestamp()),
                },
                ctx,
            )
        except AlreadyExistsError:
            return False
        return True
