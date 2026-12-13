"""WebLoginStore on DynamoDB.

- `WEBCODE#<sha256(code)>` / `CODE`: owner, `ttl` 10 min, `usedAt` once consumed.
- `WEBSESSION#<sha256(token)>` / `SESSION`: owner, `ttl` 12 h.

TTL deletion can lag, so expiry is also checked on read. A code is consumed with an
optimistic-locking update, so two requests racing with the same code can't both win.
"""

from datetime import datetime
from typing import Any

from vehibot.application.errors import NotFoundError, VersionConflictError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.system import Clock
from vehibot.domain.value_objects.ids import UserId
from vehibot.infrastructure.dynamodb.table import TTL_ATTRIBUTE, DynamoTable, Key


def _code_key(code_hash: str) -> Key:
    return Key(f"WEBCODE#{code_hash}", "CODE")


def _session_key(token_hash: str) -> Key:
    return Key(f"WEBSESSION#{token_hash}", "SESSION")


class DynamoWebLoginStore:
    def __init__(self, table: DynamoTable, clock: Clock) -> None:
        self._table = table
        self._clock = clock

    def _live(self, item: dict[str, Any] | None) -> dict[str, Any] | None:
        if item is None or int(item.get(TTL_ATTRIBUTE, 0)) <= int(self._clock.now().timestamp()):
            return None
        return item

    def save_code(
        self, code_hash: str, owner_id: UserId, expires_at: datetime, ctx: RequestContext
    ) -> None:
        self._table.create(
            _code_key(code_hash),
            {
                "entity": "web_code",
                "userId": str(owner_id),
                TTL_ATTRIBUTE: int(expires_at.timestamp()),
            },
            ctx,
        )

    def consume_code(self, code_hash: str, ctx: RequestContext) -> UserId | None:
        key = _code_key(code_hash)
        item = self._live(self._table.get(key))
        if item is None or "usedAt" in item:
            return None
        try:
            self._table.update(
                key, {"usedAt": self._clock.now().isoformat()}, int(item["version"]), ctx
            )
        except (VersionConflictError, NotFoundError):
            return None  # another request used it first, or TTL removed it
        return UserId(str(item["userId"]))

    def save_session(
        self, token_hash: str, owner_id: UserId, expires_at: datetime, ctx: RequestContext
    ) -> None:
        self._table.create(
            _session_key(token_hash),
            {
                "entity": "web_session",
                "userId": str(owner_id),
                TTL_ATTRIBUTE: int(expires_at.timestamp()),
            },
            ctx,
        )

    def session_owner(self, token_hash: str) -> UserId | None:
        item = self._live(self._table.get(_session_key(token_hash)))
        return UserId(str(item["userId"])) if item else None
