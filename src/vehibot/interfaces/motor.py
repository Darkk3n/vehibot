"""Engine worker: consumes the Telegram queue and answers each message.

Messages are never sent back to the queue for a retry (see HandleTelegramMessage): a malformed
one is logged and dropped, and a failed one gets an apology.
"""

import os
from collections.abc import Callable
from typing import Any

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities import parameters
from aws_lambda_powertools.utilities.typing import LambdaContext

from vehibot.application.errors import ApplicationError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.security import FieldCipher
from vehibot.application.tools.registry import ToolRegistry
from vehibot.application.use_cases.chat_tools import ChatTools
from vehibot.application.use_cases.converse import Converse
from vehibot.application.use_cases.handle_telegram_message import (
    HandleTelegramMessage,
    TelegramMessage,
)
from vehibot.domain.value_objects.enums import Source
from vehibot.domain.value_objects.ids import UserId
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField
from vehibot.infrastructure.bedrock.client import DEFAULT_MODEL_ID, BedrockLlmClient
from vehibot.infrastructure.dynamodb import (
    DynamoDocumentRepository,
    DynamoEventRepository,
    DynamoOwnerRepository,
    DynamoPlanRepository,
    DynamoTable,
    DynamoVehicleRepository,
)
from vehibot.infrastructure.dynamodb.conversation import DynamoConversationStore
from vehibot.infrastructure.dynamodb.dedupe import EngineClaim
from vehibot.infrastructure.logging import PowertoolsAppLogger
from vehibot.infrastructure.system import SystemClock, UlidGenerator
from vehibot.infrastructure.telegram.client import TelegramChannel
from vehibot.infrastructure.telegram.updates import from_queue_body

logger = Logger(service="vehibot")

Handle = Callable[[TelegramMessage, RequestContext], None]
CIPHER_NOT_READY = (
    "Todavía no puedo guardar placas, VIN ni números de póliza. Registra los demás datos."
)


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


class _CipherNotReady:
    """Stand-in until the KMS field cipher lands (Stage 3). Refusing to seal means a plate,
    VIN or policy number is never stored in clear; the tool reports the error to the model."""

    def seal(self, plaintext: str, field: SensitiveField, owner_id: UserId) -> SealedValue:
        raise ApplicationError(CIPHER_NOT_READY)

    def reveal(
        self, sealed: SealedValue, owner_id: UserId, ctx: RequestContext, purpose: str
    ) -> str:
        raise ApplicationError(CIPHER_NOT_READY)


_app: MotorApp | None = None


def _build() -> MotorApp:
    clock = SystemClock()
    table = DynamoTable(boto3.client("dynamodb"), os.environ["TABLE_NAME"], clock)
    owners = DynamoOwnerRepository(table)
    cipher: FieldCipher = _CipherNotReady()
    app_logger = PowertoolsAppLogger(logger)
    tools = ChatTools(
        owners,
        DynamoVehicleRepository(table),
        DynamoDocumentRepository(table),
        DynamoEventRepository(table),
        DynamoPlanRepository(table),
        cipher,
        UlidGenerator(),
        clock,
    )
    engine = Converse(
        llm=BedrockLlmClient(
            boto3.client("bedrock-runtime"), os.environ.get("MODEL_ID", DEFAULT_MODEL_ID)
        ),
        tools=ToolRegistry(tools.handlers()),
        store=DynamoConversationStore(table, clock),
        cipher=cipher,
        clock=clock,
        logger=app_logger,
    )
    token = str(parameters.get_parameter(os.environ["BOT_TOKEN_PARAM"], decrypt=True))
    return MotorApp(
        HandleTelegramMessage(
            owners, EngineClaim(table, clock), engine, TelegramChannel(token), app_logger
        )
    )


@logger.inject_lambda_context
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    global _app
    if _app is None:
        _app = _build()
    return _app(event, context.aws_request_id)
