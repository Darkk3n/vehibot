import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from aws_lambda_powertools.utilities.typing import LambdaContext

from vehibot.interfaces.health import HEALTHY_MESSAGE, UNKNOWN_ENV, build_health_body, handler


@dataclass
class FakeLambdaContext:
    function_name: str = "vehibot-test-health"
    memory_limit_in_mb: int = 128
    invoked_function_arn: str = "arn:aws:lambda:us-east-2:000000000000:function:vehibot-test-health"
    aws_request_id: str = "req-1"


def _context() -> LambdaContext:
    return cast(LambdaContext, FakeLambdaContext())


def test_body_has_status_message_and_given_time() -> None:
    fixed = datetime(2026, 12, 12, 18, 30, tzinfo=UTC)

    body = build_health_body("dev", lambda: fixed)

    assert body == {
        "status": "ok",
        "statusCode": 200,
        "message": HEALTHY_MESSAGE,
        "env": "dev",
        "timestamp": "2026-12-12T18:30:00+00:00",
    }


def test_handler_returns_200_json_with_utc_timestamp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "prod")
    event: dict[str, Any] = {"requestContext": {"requestId": "api-1"}}

    response = handler(event, _context())

    assert response["statusCode"] == 200
    assert response["headers"]["Content-Type"] == "application/json"
    body = json.loads(response["body"])
    assert body["statusCode"] == 200
    assert body["status"] == "ok"
    assert body["env"] == "prod"
    assert datetime.fromisoformat(body["timestamp"]).tzinfo is not None


def test_handler_without_env_var_reports_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ENV", raising=False)

    body = json.loads(handler({}, _context())["body"])

    assert body["env"] == UNKNOWN_ENV


def test_handler_ignores_event_content() -> None:
    response = handler({}, _context())

    assert response["statusCode"] == 200
