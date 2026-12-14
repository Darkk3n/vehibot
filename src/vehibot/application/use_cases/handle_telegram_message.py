"""One Telegram message: find who sent it, run the engine, send the reply.

The owner comes from the channel identity of the sender, never from the text or the model.
Each update is processed at most once: the queue may redeliver it (for example after a Lambda
timeout), and the engine may already have saved data, so a repeat is skipped. A failure gets
an apology instead of a retry, and the user can ask again.
"""

import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Protocol

from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import ChatChannel
from vehibot.application.ports.repositories import OwnerRepository
from vehibot.application.ports.system import AppLogger
from vehibot.application.use_cases.converse import ConverseRequest, ConverseResult
from vehibot.domain.value_objects.ids import UserId

ERROR_REPLY = "Perdón, tuve un problema para responderte. Intenta de nuevo en un momento."
WEB_COMMAND = "/web"
WEB_CODE_REPLY = (
    "Tu código para entrar al chat web es {code}. Vence en 10 minutos y sirve una sola vez. "
    "No lo compartas con nadie."
)
WEB_NOT_REGISTERED = "Primero regístrate conmigo aquí: dime tu nombre y empezamos."

IssueCode = Callable[[UserId, RequestContext], str]


def is_web_command(text: str) -> bool:
    """`/web`, also as `/web@BotName` (how Telegram sends commands picked from the menu)."""
    words = text.strip().split()
    return bool(words) and words[0].split("@")[0].lower() == WEB_COMMAND


@dataclass(frozen=True, slots=True)
class TelegramMessage:
    chat_id: int
    sender_id: int  # Telegram user id: used to find the owner, never logged
    text: str


class ProcessOnce(Protocol):
    def first_time(self, update_id: int, ctx: RequestContext) -> bool:
        """Claim the update for processing; False if it was already claimed."""
        ...


class Engine(Protocol):
    def __call__(self, request: ConverseRequest, ctx: RequestContext) -> ConverseResult: ...


class HandleTelegramMessage:
    def __init__(
        self,
        owners: OwnerRepository,
        once: ProcessOnce,
        engine: Engine,
        channel: ChatChannel,
        logger: AppLogger,
        issue_web_code: IssueCode,
    ) -> None:
        self._issue_web_code = issue_web_code
        self._owners = owners
        self._once = once
        self._engine = engine
        self._channel = channel
        self._logger = logger

    def __call__(self, message: TelegramMessage, ctx: RequestContext) -> None:
        """`ctx` comes from the handler with no actor; it is set here from the identity."""
        started = time.monotonic()
        # Raises on a storage error: nothing has run yet, so the queue's retry is safe.
        if ctx.update_id is not None and not self._once.first_time(ctx.update_id, ctx):
            self._logger.info(
                "duplicate delivery skipped",
                action="handle_message",
                source=ctx.source.value,
                requestId=ctx.request_id,
                updateId=ctx.update_id,
            )
            return
        user_id = None
        try:
            owner = self._owners.find_by_telegram_id(message.sender_id)
            user_id = owner.user_id if owner else None
            ctx = replace(ctx, actor=user_id)
            # Reminders are sent to the user's id, which is a chat only in a private chat with
            # the bot. So registration and the reminder link happen only there.
            private = message.chat_id == message.sender_id
            if owner is not None and private:
                self._ensure_reminder_link(owner.user_id, message.sender_id, ctx)
            if is_web_command(message.text):
                # Answered in code, not by the model: the code never enters a prompt or the
                # stored conversation.
                reply = (
                    WEB_CODE_REPLY.format(code=self._issue_web_code(owner.user_id, ctx))
                    if owner
                    else WEB_NOT_REGISTERED
                )
                self._channel.send_text(message.chat_id, reply)
                self._logger.info(
                    "web code issued" if owner else "web code refused: not registered",
                    action="web_code",
                    userId=str(user_id) if user_id else None,
                    source=ctx.source.value,
                    requestId=ctx.request_id,
                    updateId=ctx.update_id,
                )
                return
            result = self._engine(
                ConverseRequest(
                    conversation_id=f"telegram#{message.chat_id}",
                    text=message.text,
                    owner_id=user_id,
                    owner_name=owner.display_name if owner else None,
                    telegram_id=message.sender_id if private else None,
                ),
                ctx,
            )
            user_id = result.owner_id
            self._channel.send_text(message.chat_id, result.text)
        except Exception as exc:
            self._logger.error(
                "message failed",
                action="handle_message",
                userId=str(user_id) if user_id else None,
                source=ctx.source.value,
                requestId=ctx.request_id,
                updateId=ctx.update_id,
                errorType=type(exc).__name__,
                stack=traceback.format_exc(),
                durationMs=round((time.monotonic() - started) * 1000),
            )
            self._apologize(message.chat_id, ctx)
            return
        self._logger.info(
            "message answered",
            action="handle_message",
            userId=str(user_id) if user_id else None,
            source=ctx.source.value,
            requestId=ctx.request_id,
            updateId=ctx.update_id,
            durationMs=round((time.monotonic() - started) * 1000),
        )

    def _ensure_reminder_link(self, owner_id: UserId, sender_id: int, ctx: RequestContext) -> None:
        """Owners registered before the reverse link existed get it on their next message.
        A failure here must not cost the user their answer: it is retried next time."""
        try:
            self._owners.link_telegram(owner_id, sender_id, ctx)
        except Exception as exc:
            self._logger.warning(
                "reminder link not written",
                action="link_telegram",
                userId=str(owner_id),
                source=ctx.source.value,
                requestId=ctx.request_id,
                updateId=ctx.update_id,
                errorType=type(exc).__name__,
            )

    def _apologize(self, chat_id: int, ctx: RequestContext) -> None:
        try:
            self._channel.send_text(chat_id, ERROR_REPLY)
        except Exception as exc:
            self._logger.error(
                "apology not sent",
                action="handle_message",
                source=ctx.source.value,
                requestId=ctx.request_id,
                updateId=ctx.update_id,
                errorType=type(exc).__name__,
            )
