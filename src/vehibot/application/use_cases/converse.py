"""The engine: one user message in, one reply out, using the model with tools.

Flow: load recent context -> ask the model -> run the tools it asks for (at most
`MAX_TOOL_ROUNDS` rounds) -> store the turn (sensitive values removed, placeholders kept)
-> reveal placeholders -> return the text to send. The model never touches data directly and
never sees decrypted values.
"""

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass

from vehibot.application.errors import ApplicationError
from vehibot.application.placeholders import PlaceholderVault, redact, strip_placeholders
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import (
    ChatMessage,
    ChatTurn,
    ConversationStore,
    LlmClient,
    TextPart,
    ToolResult,
)
from vehibot.application.ports.security import FieldCipher
from vehibot.application.ports.system import AppLogger, Clock
from vehibot.application.prompts import build_system_prompt
from vehibot.application.tools.base import ToolCallContext
from vehibot.application.tools.registry import ToolRegistry
from vehibot.domain.value_objects.ids import UserId

MAX_TOOL_ROUNDS = 4
HISTORY_TURNS = 6
MAX_USER_CHARS = 2_000
FALLBACK_REPLY = "Perdón, no pude completar eso. ¿Me lo puedes decir de otra forma?"
TOO_LONG_REPLY = "Tu mensaje es muy largo. ¿Me lo puedes resumir?"
TEXT_ONLY_REPLY = "Por ahora solo entiendo mensajes de texto."
LAST_ROUND_NOTE = (
    "\n- You can't use more tools for this message. Reply now with what you already did "
    "and what is still missing."
)
REVEAL_PURPOSE = "reply"

# Some models leak their reasoning or wrap the answer in tags (seen with Nova Micro/Lite).
_REASONING = re.compile(r"<thinking>.*?(</thinking>|$)", re.DOTALL | re.IGNORECASE)
_WRAPPER_TAGS = re.compile(r"</?\s*response[^>]*>", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ConverseRequest:
    """Built by the handler. `owner_id`/`owner_name` come from the authenticated channel
    identity, or are None when this person hasn't registered yet."""

    conversation_id: str
    text: str
    owner_id: UserId | None = None
    owner_name: str | None = None
    telegram_id: int | None = None  # set by the Telegram handler in private chats only


@dataclass(frozen=True, slots=True)
class ConverseResult:
    text: str
    owner_id: UserId | None  # set if the user registered during this request
    rounds: int


def clean_reply(text: str) -> str:
    text = _WRAPPER_TAGS.sub("", _REASONING.sub("", text))
    return text.strip()


def _history(turns: Sequence[ChatTurn]) -> list[ChatMessage]:
    """Last turns as messages that start with the user and alternate roles (Converse needs
    both). Consecutive turns with the same role are merged."""
    messages: list[ChatMessage] = []
    for turn in list(turns)[-HISTORY_TURNS:]:
        if not messages and turn.role != "user":
            continue
        if messages and messages[-1].role == turn.role:
            merged = f"{messages[-1].text}\n{turn.text}"
            messages[-1] = ChatMessage(turn.role, (TextPart(merged),))
        else:
            messages.append(ChatMessage(turn.role, (TextPart(turn.text),)))
    if messages and messages[-1].role == "user":
        messages.pop()  # the new user message follows; never two user messages in a row
    return messages


class Converse:
    def __init__(
        self,
        llm: LlmClient,
        tools: ToolRegistry,
        store: ConversationStore,
        cipher: FieldCipher,
        clock: Clock,
        logger: AppLogger,
        max_rounds: int = MAX_TOOL_ROUNDS,
    ) -> None:
        self._llm = llm
        self._tools = tools
        self._store = store
        self._cipher = cipher
        self._clock = clock
        self._logger = logger
        self._max_rounds = max_rounds

    def __call__(self, request: ConverseRequest, ctx: RequestContext) -> ConverseResult:
        started = time.monotonic()
        if not request.text.strip():
            return ConverseResult(TEXT_ONLY_REPLY, request.owner_id, 0)
        if len(request.text) > MAX_USER_CHARS:
            return ConverseResult(TOO_LONG_REPLY, request.owner_id, 0)

        owner_id = request.owner_id
        owner_name = request.owner_name
        vault = PlaceholderVault()
        sensitive: list[str] = []
        tools_used: list[str] = []

        messages = _history(self._store.recent(request.conversation_id))
        messages.append(ChatMessage.user_text(request.text))
        reply = ""
        rounds = 0
        while True:
            rounds += 1
            system = build_system_prompt(self._clock.today(), owner_name)
            last_round = rounds > self._max_rounds
            if last_round:
                # Tools stay declared (Converse needs them once the history has tool blocks),
                # but the model is told to answer, so the user hears what was already saved.
                system += LAST_ROUND_NOTE
            answer = self._llm.converse(
                system, messages, self._tools.specs(registered=owner_id is not None)
            )
            messages.append(answer.message)
            uses = answer.message.tool_uses
            if answer.stop_reason != "tool_use" or not uses:
                reply = clean_reply(answer.message.text)
                break
            if last_round:
                break
            call = ToolCallContext(
                request=ctx, owner_id=owner_id, vault=vault, telegram_id=request.telegram_id
            )
            results = []
            for use in uses:
                tools_used.append(use.name)
                sensitive.extend(self._tools.sensitive_values(use.name, use.arguments))
                outcome = self._tools.execute(use.name, use.arguments, call)
                if outcome.registered_owner is not None:
                    owner_id = outcome.registered_owner
                    name = outcome.content.get("nombre")
                    owner_name = name if isinstance(name, str) else owner_name
                    call = ToolCallContext(
                        request=ctx, owner_id=owner_id, vault=vault, telegram_id=request.telegram_id
                    )
                results.append(ToolResult(use.tool_use_id, outcome.content, outcome.is_error))
            messages.append(ChatMessage("user", tuple(results)))

        reply = reply or FALLBACK_REPLY
        try:
            self._store.append(
                request.conversation_id,
                [
                    ChatTurn("user", redact(request.text, sensitive)),
                    # Placeholders are only valid within this request's vault; store a neutral
                    # marker so the model calls the tool again next time.
                    ChatTurn("assistant", strip_placeholders(redact(reply, sensitive))),
                ],
                ctx,
            )
        except ApplicationError as exc:
            # Tools may already have saved data: losing context must not turn the reply into
            # an error (two quick messages in one chat can race on the context item).
            self._logger.warning(
                "context not saved",
                action="converse",
                userId=str(owner_id) if owner_id else None,
                source=ctx.source.value,
                requestId=ctx.request_id,
                updateId=ctx.update_id,
                errorType=type(exc).__name__,
            )
        # The model sometimes echoes a value the user just typed ("guardé la placa ABC123D")
        # although the prompt says not to. Remove those before sending; markers for values the
        # user asked to see are revealed after, so they still show.
        final = vault.reveal_in(redact(reply, sensitive), self._cipher, ctx, REVEAL_PURPOSE)
        self._logger.info(
            "converse",
            action="converse",
            userId=str(owner_id) if owner_id else None,
            source=ctx.source.value,
            requestId=ctx.request_id,
            updateId=ctx.update_id,
            rounds=rounds,
            tools=",".join(tools_used),
            fallback=reply == FALLBACK_REPLY,
            durationMs=round((time.monotonic() - started) * 1000),
        )
        return ConverseResult(final, owner_id, rounds)
