"""Conversation-side ports, owned by Gerardo (AI engine, Telegram, web chat).

The model never sees decrypted values: tool results carry placeholders such as {{PLACA:1}},
and the engine swaps them for the real values only right before the reply is sent.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from vehibot.application.ports.context import RequestContext

Role = Literal["user", "assistant"]
StopReason = Literal["end_turn", "tool_use", "max_tokens", "other"]


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class ToolUse:
    """The model asks to run a tool. `arguments` is untrusted: tools validate it."""

    tool_use_id: str
    name: str
    arguments: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolResult:
    tool_use_id: str
    content: Mapping[str, object]
    is_error: bool = False


Part = TextPart | ToolUse | ToolResult


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """One message sent to the model: text, tool calls (assistant) or tool results (user)."""

    role: Role
    parts: tuple[Part, ...]

    @classmethod
    def user_text(cls, text: str) -> "ChatMessage":
        return cls("user", (TextPart(text),))

    @classmethod
    def assistant_text(cls, text: str) -> "ChatMessage":
        return cls("assistant", (TextPart(text),))

    @property
    def text(self) -> str:
        return "".join(p.text for p in self.parts if isinstance(p, TextPart))

    @property
    def tool_uses(self) -> tuple[ToolUse, ...]:
        return tuple(p for p in self.parts if isinstance(p, ToolUse))


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """What the model is told about a tool. `input_schema` is a JSON Schema object."""

    name: str
    description: str
    input_schema: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class LlmReply:
    message: ChatMessage
    stop_reason: StopReason
    input_tokens: int = 0
    output_tokens: int = 0


class LlmClient(Protocol):
    """Implemented in infrastructure/bedrock with the Converse API."""

    def converse(
        self,
        system_prompt: str,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSpec],
    ) -> LlmReply: ...


@dataclass(frozen=True, slots=True)
class ChatTurn:
    """One message of short-term context (last 6, TTL 1 h). Text only, and it may contain
    placeholders, never decrypted values."""

    role: Role
    text: str


class ConversationStore(Protocol):
    """Short-term context, keyed by conversation rather than by owner, because the conversation
    starts before the owner is registered (registration happens in the chat).

    `conversation_id` is opaque here; the handler builds it from the channel (for example the
    Telegram chat). Implementations keep only the most recent turns and expire them after 1 h.
    """

    def recent(self, conversation_id: str) -> Sequence[ChatTurn]: ...

    def append(
        self, conversation_id: str, turns: Sequence[ChatTurn], ctx: RequestContext
    ) -> None: ...


class ChatChannel(Protocol):
    """Implemented in infrastructure/telegram. The web chat returns its reply in the HTTP
    response instead."""

    def send_text(self, chat_id: int, text: str) -> None:
        """`text` is final: placeholders were already replaced with the revealed values."""
        ...
