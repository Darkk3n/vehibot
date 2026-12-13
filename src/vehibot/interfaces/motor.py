"""Engine worker: consumes the Telegram queue and answers each message.

Messages are never sent back to the queue for a retry (see HandleTelegramMessage): a malformed
one is logged and dropped, and a failed one gets an apology.
"""

import os
from collections.abc import Callable
from typing import Any

from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities import parameters
from aws_lambda_powertools.utilities.typing import LambdaContext

from vehibot.application.ports.context import RequestContext
from vehibot.application.use_cases.handle_telegram_message import (
    HandleTelegramMessage,
    TelegramMessage,
)
from vehibot.application.use_cases.web_access import IssueWebCode
from vehibot.domain.value_objects.enums import Source
from vehibot.infrastructure.dynamodb.dedupe import EngineClaim
from vehibot.infrastructure.telegram.client import TelegramChannel
from vehibot.infrastructure.telegram.updates import from_queue_body
from vehibot.interfaces.wiring import build_wiring

logger = Logger(service="vehibot")

Handle = Callable[[TelegramMessage, RequestContext], None]


class MotorApp:
    def __init__(self, handle: Handle) -> None:
        self._handle = handle

    def __call__(self, event: dict[str, Any], request_id: str) -> dict[str, Any]:
        for record in event.get("Records", []):
            try:
                message = from_queue_body(str(record.get("body", "")))
            except ValueError:
                logger.warning(
                    "motor dropped malformed message",
                    extra={
                        "action": "motor",
                        "source": Source.TELEGRAM.value,
                        "requestId": request_id,
                    },
                )
                continue
            ctx = RequestContext(
                source=Source.TELEGRAM, request_id=request_id, update_id=message.update_id
            )
            self._handle(TelegramMessage(message.chat_id, message.sender_id, message.text), ctx)
        return {"batchItemFailures": []}


_app: MotorApp | None = None


def _build() -> MotorApp:
    wired = build_wiring(logger)
    token = str(parameters.get_parameter(os.environ["BOT_TOKEN_PARAM"], decrypt=True))
    return MotorApp(
        HandleTelegramMessage(
            wired.owners,
            EngineClaim(wired.table, wired.clock),
            wired.engine,
            TelegramChannel(token),
            wired.logger,
            IssueWebCode(wired.logins, wired.clock),
        )
    )


@logger.inject_lambda_context
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    global _app
    if _app is None:
        _app = _build()
    return _app(event, context.aws_request_id)
