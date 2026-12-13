"""One Telegram message: find who sent it, run the engine, send the reply.

The owner comes from the channel identity of the sender, never from the text or the model.
Each update is processed at most once: the queue may redeliver it (for example after a Lambda
timeout), and the engine may already have saved data, so a repeat is skipped. A failure gets
an apology instead of a retry, and the user can ask again.
"""

import time
import traceback
from dataclasses import dataclass, replace
from typing import Protocol

from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import ChatChannel
from vehibot.application.ports.repositories import OwnerRepository
from vehibot.application.ports.system import AppLogger
from vehibot.application.use_cases.converse import ConverseRequest, ConverseResult

ERROR_REPLY = "Perdón, tuve un problema para responderte. Intenta de nuevo en un momento."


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
    ) -> None:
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
            result = self._engine(
                ConverseRequest(
                    conversation_id=f"telegram#{message.chat_id}",
                    text=message.text,
                    owner_id=user_id,
                    owner_name=owner.display_name if owner else None,
                    telegram_id=message.sender_id,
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
