import json
from typing import Any

import pytest

from vehibot.infrastructure.telegram.updates import (
    IncomingMessage,
    from_queue_body,
    parse_update,
    to_queue_body,
)


def update(**message: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "message_id": 5,
        "chat": {"id": 42, "type": "private"},
        "from": {"id": 4242, "is_bot": False, "first_name": "Ana"},
        "text": "hola",
    }
    base.update(message)
    return {"update_id": 900, "message": base}


def test_private_text_message_is_parsed() -> None:
    assert parse_update(update()) == IncomingMessage(900, 42, 4242, "hola")


def test_non_text_message_keeps_empty_text() -> None:
    raw = update()
    del raw["message"]["text"]
    raw["message"]["photo"] = [{"file_id": "x"}]
    assert parse_update(raw) == IncomingMessage(900, 42, 4242, "")


@pytest.mark.parametrize(
    "raw",
    [
        {"update_id": 900, "edited_message": update()["message"]},
        update(chat={"id": -100, "type": "group"}),
        update(**{"from": {"id": 1, "is_bot": True}}),
        update(chat={"id": "42", "type": "private"}),
        {"update_id": "900", "message": update()["message"]},
        {"update_id": True, "message": update()["message"]},
        {"message": update()["message"]},
    ],
)
def test_updates_we_do_not_handle_are_ignored(raw: dict[str, Any]) -> None:
    assert parse_update(raw) is None


def test_queue_body_round_trip() -> None:
    message = IncomingMessage(900, 42, 4242, "¿cuándo vence mi póliza?")
    assert from_queue_body(to_queue_body(message)) == message


@pytest.mark.parametrize(
    "body",
    ["[]", "{}", json.dumps({"update_id": 1, "chat_id": 2, "sender_id": 3}), "not json"],
)
def test_bad_queue_body_raises_value_error(body: str) -> None:
    with pytest.raises(ValueError):
        from_queue_body(body)
