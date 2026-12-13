"""GET /health: public liveness check (no authentication).

Returns the current UTC time, status code 200 and a short message. It touches no
data, secrets or AWS services, so it is safe to expose without auth.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.typing import LambdaContext

HEALTHY_MESSAGE = "VehiBot service is healthy"

logger = Logger(service="vehibot")


def build_health_body(now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict[str, Any]:
    return {
        "status": "ok",
        "statusCode": 200,
        "message": HEALTHY_MESSAGE,
        "timestamp": now().isoformat(),
    }


@logger.inject_lambda_context
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    body = build_health_body()
    request_id = event.get("requestContext", {}).get("requestId")
    logger.info(
        "health check", extra={"action": "health", "source": "http", "requestId": request_id}
    )
    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
        "body": json.dumps(body),
    }
