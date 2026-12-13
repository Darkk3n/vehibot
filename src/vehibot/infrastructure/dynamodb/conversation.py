"""ConversationStore on DynamoDB: `CONV#<conversationId>` / `TURNS`, last 6 turns, TTL 1 h.

One item per conversation holding the recent turns as a list. Each append reads the item and
writes it back with optimistic locking (DynamoTable); on a conflict it re-reads once.
"""

from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from vehibot.application.errors import AlreadyExistsError, NotFoundError, VersionConflictError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import ChatTurn
from vehibot.application.ports.system import Clock
from vehibot.infrastructure.dynamodb.table import TTL_ATTRIBUTE, DynamoTable, Key

MAX_TURNS = 6
CONTEXT_TTL = timedelta(hours=1)


def _key(conversation_id: str) -> Key:
    return Key(f"CONV#{conversation_id}", "TURNS")


def _turns(item: dict[str, Any]) -> list[ChatTurn]:
    turns = []
    for raw in item.get("turns", []):
        role, text = raw.get("role"), raw.get("text")
        if role in ("user", "assistant") and isinstance(text, str):
            turns.append(ChatTurn(role, text))
    return turns


class DynamoConversationStore:
    def __init__(self, table: DynamoTable, clock: Clock) -> None:
        self._table = table
        self._clock = clock

    def _expired(self, item: dict[str, Any]) -> bool:
        # TTL deletion can lag by hours, so expired items are treated as missing.
        return int(item.get(TTL_ATTRIBUTE, 0)) <= int(self._clock.now().timestamp())

    def recent(self, conversation_id: str) -> Sequence[ChatTurn]:
        item = self._table.get(_key(conversation_id))
        return [] if item is None or self._expired(item) else _turns(item)

    def append(self, conversation_id: str, turns: Sequence[ChatTurn], ctx: RequestContext) -> None:
        for attempt in range(2):
            try:
                self._write(conversation_id, turns, ctx)
                return
            # NotFoundError: TTL deleted the item between our read and update.
            except (VersionConflictError, AlreadyExistsError, NotFoundError):
                if attempt == 1:
                    raise VersionConflictError("Conversation changed while saving") from None

    def _write(self, conversation_id: str, turns: Sequence[ChatTurn], ctx: RequestContext) -> None:
        key = _key(conversation_id)
        current = self._table.get(key)
        # An expired item is overwritten with the new turns, not appended to.
        kept = [] if current is None or self._expired(current) else _turns(current)
        kept.extend(turns)
        attributes: dict[str, object] = {
            "entity": "conversation",
            "turns": [{"role": t.role, "text": t.text} for t in kept[-MAX_TURNS:]],
            TTL_ATTRIBUTE: int((self._clock.now() + CONTEXT_TTL).timestamp()),
        }
        if current is None:
            self._table.create(key, attributes, ctx)
        else:
            self._table.update(key, attributes, int(current["version"]), ctx)
