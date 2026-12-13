"""POST /webhook: Telegram calls this for every update.

Check the secret header, ignore what we don't handle, claim the update_id (dedupe), enqueue,
and answer 200 quickly. The engine runs later from the queue. No table reads, KMS or Bedrock.
"""

import base64
import binascii
import hmac
import json
import os
from collections.abc import Callable
from typing import Any, Protocol

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities import parameters
from aws_lambda_powertools.utilities.typing import LambdaContext

from vehibot.application.ports.context import RequestContext
from vehibot.domain.value_objects.enums import Source
from vehibot.infrastructure.dynamodb.dedupe import UpdateDeduper
from vehibot.infrastructure.dynamodb.table import DynamoTable
from vehibot.infrastructure.system import SystemClock
from vehibot.infrastructure.telegram.updates import parse_update, to_queue_body

SECRET_HEADER = "x-telegram-bot-api-secret-token"  # noqa: S105 - header name
MAX_BODY_BYTES = 64 * 1024
SECRET_CACHE_SECONDS = 300

logger = Logger(service="vehibot")


class Deduper(Protocol):
    def claim(self, update_id: int, ctx: RequestContext) -> bool: ...

    def mark_failed(self, update_id: int, ctx: RequestContext) -> None: ...


def _response(status: int) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": "{}"}


def _body(event: dict[str, Any]) -> bytes | None:
    raw = event.get("body") or ""
    try:
        data = (
            base64.b64decode(raw, validate=True) if event.get("isBase64Encoded") else raw.encode()
        )
    except (binascii.Error, ValueError):
        return None
    return data if len(data) <= MAX_BODY_BYTES else None


class WebhookApp:
    def __init__(
        self,
        secret: Callable[[], str],
        deduper: Deduper,
        enqueue: Callable[[str], None],
    ) -> None:
        self._secret = secret
        self._deduper = deduper
        self._enqueue = enqueue

    def __call__(self, event: dict[str, Any]) -> dict[str, Any]:
        request_id = str(event.get("requestContext", {}).get("requestId", ""))
        log: dict[str, object] = {
            "action": "webhook",
            "source": Source.TELEGRAM.value,
            "requestId": request_id,
        }
        headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
        given = headers.get(SECRET_HEADER, "")
        if not isinstance(given, str) or not hmac.compare_digest(
            given.encode(), self._secret().encode()
        ):
            logger.warning("webhook rejected: bad secret", extra=log)
            return _response(401)

        # From here Telegram is the caller: anything we can't use gets a 200, or it retries.
        body = _body(event)
        try:
            update = json.loads(body) if body is not None else None
        except ValueError:
            update = None
        message = parse_update(update) if isinstance(update, dict) else None
        if message is None:
            logger.info("webhook ignored update", extra=log)
            return _response(200)

        log["updateId"] = message.update_id
        ctx = RequestContext(
            source=Source.TELEGRAM, request_id=request_id, update_id=message.update_id
        )
        if not self._deduper.claim(message.update_id, ctx):
            logger.info("webhook duplicate update", extra=log)
            return _response(200)
        try:
            self._enqueue(to_queue_body(message))
        except Exception as exc:
            logger.exception(
                "webhook enqueue failed", extra={**log, "errorType": type(exc).__name__}
            )
            # Release the claim so Telegram's retry is accepted, then make it retry.
            try:
                self._deduper.mark_failed(message.update_id, ctx)
            except Exception as release_exc:
                # The claim stays `queued`: Telegram's retry will be treated as a duplicate.
                logger.exception(
                    "webhook claim not released; update will be dropped",
                    extra={**log, "errorType": type(release_exc).__name__},
                )
            return _response(500)
        logger.info("webhook enqueued update", extra=log)
        return _response(200)


_app: WebhookApp | None = None


def _build() -> WebhookApp:
    queue_url = os.environ["QUEUE_URL"]
    secret_param = os.environ["WEBHOOK_SECRET_PARAM"]
    sqs = boto3.client("sqs")
    clock = SystemClock()
    table = DynamoTable(boto3.client("dynamodb"), os.environ["TABLE_NAME"], clock)

    def secret() -> str:
        value = parameters.get_parameter(secret_param, decrypt=True, max_age=SECRET_CACHE_SECONDS)
        return str(value)

    def enqueue(body: str) -> None:
        sqs.send_message(QueueUrl=queue_url, MessageBody=body)

    return WebhookApp(secret, UpdateDeduper(table, clock), enqueue)


@logger.inject_lambda_context
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    global _app
    if _app is None:
        _app = _build()
    return _app(event)
