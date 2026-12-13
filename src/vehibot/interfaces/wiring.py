"""Builds the engine and its ports once per Lambda container (motor and web chat share it)."""

import os
from dataclasses import dataclass

import boto3
from aws_lambda_powertools import Logger
from botocore.config import Config

from vehibot.application.ports.security import FieldCipher
from vehibot.application.tools.registry import ToolRegistry
from vehibot.application.use_cases.chat_tools import ChatTools
from vehibot.application.use_cases.converse import Converse
from vehibot.infrastructure.bedrock.client import DEFAULT_MODEL_ID, BedrockLlmClient
from vehibot.infrastructure.dynamodb import (
    DynamoAuditLog,
    DynamoDocumentRepository,
    DynamoEventRepository,
    DynamoOwnerRepository,
    DynamoPlanRepository,
    DynamoTable,
    DynamoVehicleRepository,
)
from vehibot.infrastructure.dynamodb.conversation import DynamoConversationStore
from vehibot.infrastructure.dynamodb.web_login import DynamoWebLoginStore
from vehibot.infrastructure.kms.field_cipher import KmsFieldCipher
from vehibot.infrastructure.logging import PowertoolsAppLogger
from vehibot.infrastructure.system import SystemClock, UlidGenerator

# A model call normally takes 1-3 s. Without limits botocore waits 60 s and retries, which would
# outlast the web route (29 s) and the engine (30 s); a timed-out turn may already have saved
# data. Fail fast instead: the user gets an apology and can ask again.
BEDROCK_CONFIG = Config(
    connect_timeout=3, read_timeout=12, retries={"mode": "standard", "max_attempts": 2}
)


@dataclass(frozen=True, slots=True)
class Wiring:
    clock: SystemClock
    table: DynamoTable
    owners: DynamoOwnerRepository
    logins: DynamoWebLoginStore
    engine: Converse
    logger: PowertoolsAppLogger


def build_wiring(logger: Logger) -> Wiring:
    clock = SystemClock()
    table = DynamoTable(boto3.client("dynamodb"), os.environ["TABLE_NAME"], clock)
    owners = DynamoOwnerRepository(table)
    ids = UlidGenerator()
    app_logger = PowertoolsAppLogger(logger)
    cipher: FieldCipher = KmsFieldCipher(
        boto3.client("kms"),
        os.environ["FIELD_KEY_ARN"],
        DynamoAuditLog(table, clock, ids),
        app_logger,
    )
    tools = ChatTools(
        owners,
        DynamoVehicleRepository(table),
        DynamoDocumentRepository(table),
        DynamoEventRepository(table),
        DynamoPlanRepository(table),
        cipher,
        ids,
        clock,
    )
    engine = Converse(
        llm=BedrockLlmClient(
            boto3.client("bedrock-runtime", config=BEDROCK_CONFIG),
            os.environ.get("MODEL_ID", DEFAULT_MODEL_ID),
        ),
        tools=ToolRegistry(tools.handlers()),
        store=DynamoConversationStore(table, clock),
        cipher=cipher,
        clock=clock,
        logger=app_logger,
    )
    return Wiring(clock, table, owners, DynamoWebLoginStore(table, clock), engine, app_logger)
