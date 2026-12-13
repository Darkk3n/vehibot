"""Telegram updates in, queue messages out. Standard library only.

Only private-chat messages from people are handled. Edits, channel posts, groups and bots are
ignored, because the owner is identified by the sender of a one-to-one chat. A message without
text (photo, sticker, voice) is kept with empty text so the engine can say it only reads text.
"""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class IncomingMessage:
    """What the webhook enqueues and the engine consumes. `sender_id` is the Telegram user id:
    it travels in the queue but is never logged."""

    update_id: int
    chat_id: int
    sender_id: int
    text: str


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_update(update: Mapping[str, Any]) -> IncomingMessage | None:
    """The message to answer, or None when the update is not one we handle."""
    update_id = _int(update.get("update_id"))
    message = update.get("message")
    if update_id is None or not isinstance(message, Mapping):
        return None
    chat = message.get("chat")
    sender = message.get("from")
    if not isinstance(chat, Mapping) or not isinstance(sender, Mapping):
        return None
    if chat.get("type") != "private" or sender.get("is_bot") is True:
        return None
    chat_id, sender_id = _int(chat.get("id")), _int(sender.get("id"))
    if chat_id is None or sender_id is None:
        return None
    text = message.get("text")
    return IncomingMessage(update_id, chat_id, sender_id, text if isinstance(text, str) else "")


def to_queue_body(message: IncomingMessage) -> str:
    return json.dumps(asdict(message), ensure_ascii=False)


def from_queue_body(body: str) -> IncomingMessage:
    """Raises ValueError if the body is not a message the webhook produced."""
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("Queue message is not an object")
    ids = [_int(data.get(k)) for k in ("update_id", "chat_id", "sender_id")]
    text = data.get("text")
    if any(i is None for i in ids) or not isinstance(text, str):
        raise ValueError("Queue message is missing fields")
    update_id, chat_id, sender_id = (i for i in ids if i is not None)
    return IncomingMessage(update_id, chat_id, sender_id, text)
