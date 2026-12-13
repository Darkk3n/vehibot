import base64
import json
from typing import Any

from vehibot.application.ports.context import RequestContext
from vehibot.application.use_cases.handle_telegram_message import TelegramMessage
from vehibot.application.use_cases.web_access import WebReply
from vehibot.domain.value_objects.enums import Source
from vehibot.infrastructure.telegram.updates import IncomingMessage, to_queue_body
from vehibot.interfaces.motor import MotorApp
from vehibot.interfaces.web_chat import WebChatApp
from vehibot.interfaces.webhook import MAX_BODY_BYTES, WebhookApp

SECRET = "s3cr3t-token_ABC"
UPDATE = {
    "update_id": 900,
    "message": {
        "chat": {"id": 42, "type": "private"},
        "from": {"id": 4242, "is_bot": False},
        "text": "hola",
    },
}


class FakeDeduper:
    def __init__(self) -> None:
        self.claimed: set[int] = set()
        self.failed: list[int] = []
        self.contexts: list[RequestContext] = []

    def claim(self, update_id: int, ctx: RequestContext) -> bool:
        self.contexts.append(ctx)
        if update_id in self.claimed:
            return False
        self.claimed.add(update_id)
        return True

    def mark_failed(self, update_id: int, ctx: RequestContext) -> None:
        self.failed.append(update_id)
        self.claimed.discard(update_id)


def event(body: Any = UPDATE, secret: str | None = SECRET, b64: bool = False) -> dict[str, Any]:
    raw = body if isinstance(body, str) else json.dumps(body)
    headers = {"X-Telegram-Bot-Api-Secret-Token": secret} if secret is not None else {}
    return {
        "headers": headers,
        "body": base64.b64encode(raw.encode()).decode() if b64 else raw,
        "isBase64Encoded": b64,
        "requestContext": {"requestId": "api-req-1"},
    }


def app(queue: list[str], deduper: FakeDeduper | None = None, fail: bool = False) -> WebhookApp:
    def enqueue(body: str) -> None:
        if fail:
            raise RuntimeError("sqs down")
        queue.append(body)

    return WebhookApp(lambda: SECRET, deduper or FakeDeduper(), enqueue)


# --- webhook ---------------------------------------------------------------------------------


def test_valid_update_is_enqueued_once() -> None:
    queue: list[str] = []
    deduper = FakeDeduper()
    webhook = app(queue, deduper)
    assert webhook(event())["statusCode"] == 200
    assert webhook(event())["statusCode"] == 200  # Telegram retry
    assert queue == [to_queue_body(IncomingMessage(900, 42, 4242, "hola"))]
    ctx = deduper.contexts[0]
    assert ctx.request_id == "api-req-1" and ctx.update_id == 900 and ctx.actor is None


def test_base64_body_is_accepted() -> None:
    queue: list[str] = []
    assert app(queue)(event(b64=True))["statusCode"] == 200
    assert len(queue) == 1


def test_missing_or_wrong_secret_is_rejected() -> None:
    queue: list[str] = []
    assert app(queue)(event(secret=None))["statusCode"] == 401
    assert app(queue)(event(secret="nope"))["statusCode"] == 401
    assert queue == []


def test_unusable_bodies_get_200_and_are_not_enqueued() -> None:
    queue: list[str] = []
    webhook = app(queue)
    for body in [
        "not json",
        "[]",
        {"update_id": 1, "edited_message": {}},
        "x" * (MAX_BODY_BYTES + 1),
    ]:
        assert webhook(event(body))["statusCode"] == 200
    assert queue == []


def test_enqueue_failure_releases_the_claim_and_asks_for_a_retry() -> None:
    deduper = FakeDeduper()
    assert app([], deduper, fail=True)(event())["statusCode"] == 500
    assert deduper.failed == [900]
    queue: list[str] = []
    assert app(queue, deduper)(event())["statusCode"] == 200
    assert len(queue) == 1


# --- motor -----------------------------------------------------------------------------------


def test_motor_handles_each_record_and_drops_malformed_ones() -> None:
    handled: list[tuple[TelegramMessage, RequestContext]] = []
    motor = MotorApp(lambda message, ctx: handled.append((message, ctx)))
    good = to_queue_body(IncomingMessage(900, 42, 4242, "hola"))
    result = motor({"Records": [{"body": "garbage"}, {"body": good}]}, "lambda-req-1")
    assert result == {"batchItemFailures": []}
    assert len(handled) == 1
    message, ctx = handled[0]
    assert message == TelegramMessage(42, 4242, "hola")
    assert ctx.request_id == "lambda-req-1" and ctx.update_id == 900 and ctx.actor is None


def test_failed_release_still_returns_500() -> None:
    class StuckDeduper(FakeDeduper):
        def mark_failed(self, update_id: int, ctx: RequestContext) -> None:
            raise RuntimeError("dynamodb down")

    assert app([], StuckDeduper(), fail=True)(event())["statusCode"] == 500


# --- web chat --------------------------------------------------------------------------------


def web_event(route: str, body: Any, token: str | None = None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return {
        "routeKey": route,
        "headers": headers,
        "body": body if isinstance(body, str) else json.dumps(body),
        "isBase64Encoded": False,
        "requestContext": {"requestId": "api-req-2"},
    }


def web_app(answers: list[tuple[str, str]]) -> WebChatApp:
    def start(code: str, ctx: RequestContext) -> str | None:
        assert ctx.source is Source.WEB and ctx.actor is None
        return "tok-1" if code == "ABCD-EFGH" else None

    def answer(token: str, message: str, ctx: RequestContext) -> WebReply | None:
        if token != "tok-1":
            return None
        answers.append((token, message))
        return WebReply("Hola, Ana.")

    return WebChatApp(start, answer)


def test_web_session_route() -> None:
    app_ = web_app([])
    ok = app_(web_event("POST /chat/session", {"code": "ABCD-EFGH"}))
    assert ok["statusCode"] == 200 and json.loads(ok["body"]) == {"token": "tok-1"}
    assert ok["headers"]["Cache-Control"] == "no-store"
    assert app_(web_event("POST /chat/session", {"code": "WRONG"}))["statusCode"] == 401
    assert app_(web_event("POST /chat/session", {"code": 5}))["statusCode"] == 400
    assert app_(web_event("POST /chat/session", "not json"))["statusCode"] == 400


def test_web_chat_route() -> None:
    answers: list[tuple[str, str]] = []
    app_ = web_app(answers)
    ok = app_(web_event("POST /chat", {"message": "hola"}, token="tok-1"))
    assert ok["statusCode"] == 200 and json.loads(ok["body"]) == {"reply": "Hola, Ana."}
    assert answers == [("tok-1", "hola")]
    assert app_(web_event("POST /chat", {"message": "hola"}))["statusCode"] == 401
    assert app_(web_event("POST /chat", {"message": "hola"}, token="forged"))["statusCode"] == 401
    assert app_(web_event("POST /chat", {"text": "hola"}, token="tok-1"))["statusCode"] == 400
    assert app_(web_event("GET /other", {}))["statusCode"] == 404


def test_web_chat_errors_are_500_without_details() -> None:
    def boom(token: str, message: str, ctx: RequestContext) -> WebReply | None:
        raise RuntimeError("bedrock down")

    response = WebChatApp(lambda c, ctx: None, boom)(
        web_event("POST /chat", {"message": "hola"}, token="tok-1")
    )
    assert response["statusCode"] == 500 and response["body"] == "{}"
