"""Daily reminders, invoked by EventBridge Scheduler (vehibot-${Env}-reminders).

Built on its own instead of from `wiring.py`: this function has no field key, no model and
no queue. It reads the due-date index, updates `lastNotifiedOn` and sends Telegram messages.
"""

import os
from collections.abc import Callable
from typing import Any

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities import parameters
from aws_lambda_powertools.utilities.typing import LambdaContext

from vehibot.application.ports.context import RequestContext
from vehibot.application.use_cases.send_reminders import ReminderRun, SendReminders
from vehibot.domain.value_objects.enums import Source
from vehibot.infrastructure.dynamodb import (
    DynamoDueItemsQuery,
    DynamoOwnerRepository,
    DynamoTable,
    DynamoVehicleRepository,
)
from vehibot.infrastructure.logging import PowertoolsAppLogger
from vehibot.infrastructure.system import SystemClock
from vehibot.infrastructure.telegram.client import TelegramChannel

logger = Logger(service="vehibot")

Run = Callable[[RequestContext], ReminderRun]


def run_reminders(run: Run, request_id: str) -> dict[str, Any]:
    result = run(RequestContext(source=Source.SCHEDULER, request_id=request_id))
    return {
        "ownersNotified": result.owners_notified,
        "itemsNotified": result.items_notified,
        "ownersSkipped": result.owners_skipped,
        "ownersFailed": result.owners_failed,
    }


_run: Run | None = None


def _build() -> Run:
    clock = SystemClock()
    table = DynamoTable(boto3.client("dynamodb"), os.environ["TABLE_NAME"], clock)
    token = str(parameters.get_parameter(os.environ["BOT_TOKEN_PARAM"], decrypt=True))
    return SendReminders(
        DynamoDueItemsQuery(table),
        DynamoVehicleRepository(table),
        DynamoOwnerRepository(table),
        TelegramChannel(token),
        clock,
        PowertoolsAppLogger(logger),
    )


@logger.inject_lambda_context
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    global _run
    if _run is None:
        _run = _build()
    return run_reminders(_run, context.aws_request_id)
