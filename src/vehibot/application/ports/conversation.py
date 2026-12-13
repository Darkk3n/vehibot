"""DRAFT, owned by Gerardo: conversation-side ports.

Placeholders so the application layer has the whole contract in one PR. Gerardo decides the
final shape (tool-call format, streaming, turn storage) when he builds the engine in Stage 3.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from vehibot.domain.value_objects.ids import UserId


@dataclass(frozen=True, slots=True)
class ChatTurn:
    """One message in the short-term context (last 6 turns, TTL 1 h). Contains placeholders such
    as {{PLACA:veh1}}, never decrypted values."""

    role: Literal["user", "assistant"]
    text: str


@dataclass(frozen=True, slots=True)
class ToolCall:
    tool_use_id: str
    name: str
    arguments: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class LlmReply:
    text: str | None
    tool_calls: Sequence[ToolCall] = ()


class LlmClient(Protocol):
    def converse(
        self,
        system_prompt: str,
        turns: Sequence[ChatTurn],
        tools: Sequence[Mapping[str, object]],
    ) -> LlmReply: ...


class ConversationStore(Protocol):
    def recent(self, owner_id: UserId) -> Sequence[ChatTurn]: ...

    def append(self, owner_id: UserId, turns: Sequence[ChatTurn]) -> None: ...


class ChatChannel(Protocol):
    def send_text(self, chat_id: int, text: str) -> None:
        """Placeholders are substituted with revealed values just before this call."""
        ...
