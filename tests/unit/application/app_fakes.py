"""Fake ports for application tests (imported by tests in this folder)."""

from collections.abc import Sequence
from datetime import UTC, date, datetime

from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import ChatMessage, ChatTurn, LlmReply, ToolSpec
from vehibot.domain.value_objects.enums import Source
from vehibot.domain.value_objects.ids import UserId
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField

OWNER = UserId("01JF0000000000000000000001")
NEW_OWNER = UserId("01JF0000000000000000000002")
CTX = RequestContext(source=Source.TELEGRAM, request_id="req-1", actor=OWNER, update_id=7)


class FakeLlm:
    """Replays scripted replies and records what it was sent."""

    def __init__(self, replies: Sequence[LlmReply]) -> None:
        self._replies = list(replies)
        self.calls: list[tuple[str, list[ChatMessage], list[str]]] = []

    def converse(
        self, system_prompt: str, messages: Sequence[ChatMessage], tools: Sequence[ToolSpec]
    ) -> LlmReply:
        self.calls.append((system_prompt, list(messages), [t.name for t in tools]))
        return self._replies.pop(0)


class FakeStore:
    def __init__(self, turns: Sequence[ChatTurn] = ()) -> None:
        self.turns: dict[str, list[ChatTurn]] = {"chat-1": list(turns)} if turns else {}

    def recent(self, conversation_id: str) -> Sequence[ChatTurn]:
        return self.turns.get(conversation_id, [])

    def append(self, conversation_id: str, turns: Sequence[ChatTurn], ctx: RequestContext) -> None:
        self.turns.setdefault(conversation_id, []).extend(turns)


class FakeCipher:
    """'Encrypts' by prefixing; records every reveal like the real one audits it."""

    def __init__(self) -> None:
        self.reveals: list[tuple[str, UserId, str]] = []

    def seal(self, plaintext: str, field: SensitiveField, owner_id: UserId) -> SealedValue:
        return SealedValue(field, f"ct:{plaintext}".encode())

    def reveal(
        self, sealed: SealedValue, owner_id: UserId, ctx: RequestContext, purpose: str
    ) -> str:
        self.reveals.append((sealed.kind.value, owner_id, purpose))
        return sealed.ciphertext.decode().removeprefix("ct:")


class FakeClock:
    def now(self) -> datetime:
        return datetime(2026, 12, 12, 18, 0, tzinfo=UTC)

    def today(self, timezone: str = "America/Mexico_City") -> date:
        return date(2026, 12, 12)


class FakeLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, str, dict[str, object]]] = []

    def debug(self, message: str, **fields: object) -> None:
        self.records.append(("DEBUG", message, fields))

    def info(self, message: str, **fields: object) -> None:
        self.records.append(("INFO", message, fields))

    def warning(self, message: str, **fields: object) -> None:
        self.records.append(("WARNING", message, fields))

    def error(self, message: str, **fields: object) -> None:
        self.records.append(("ERROR", message, fields))
