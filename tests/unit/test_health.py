import json
from datetime import UTC, datetime

from vehibot.interfaces.health import HEALTHY_MESSAGE, build_health_body, handler


def test_body_has_status_message_and_given_time() -> None:
    fixed = datetime(2026, 12, 12, 18, 30, tzinfo=UTC)

    body = build_health_body(lambda: fixed)

    assert body == {
        "status": "ok",
        "statusCode": 200,
        "message": HEALTHY_MESSAGE,
        "timestamp": "2026-12-12T18:30:00+00:00",
    }


def test_handler_returns_200_json_with_utc_timestamp() -> None:
    response = handler({}, None)

    assert response["statusCode"] == 200
    assert response["headers"]["Content-Type"] == "application/json"
    body = json.loads(response["body"])
    assert body["statusCode"] == 200
    assert body["status"] == "ok"
    assert datetime.fromisoformat(body["timestamp"]).tzinfo is not None
