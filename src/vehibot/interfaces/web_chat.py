"""Web chat: POST /chat/session and POST /chat (synchronous, same engine as Telegram).

- POST /chat/session {code} -> {token}: trades the one-time code from the bot's /web command.
- POST /chat {message} with `Authorization: Bearer <token>` -> {reply}.

401 means a wrong code or an unknown/expired session; the page then asks for a new code.
Never logs the message, the code or the token.
"""

import base64
import binascii
import json
import traceback
from collections.abc import Callable
from typing import Any

from aws_lambda_powertools import Logger
from aws_lambda_powertools.utilities.typing import LambdaContext

from vehibot.application.ports.context import RequestContext
from vehibot.application.use_cases.web_access import (
    AnswerWebMessage,
    StartWebSession,
    WebReply,
)
from vehibot.domain.value_objects.enums import Source
from vehibot.interfaces.wiring import build_wiring

MAX_BODY_BYTES = 16 * 1024
SESSION_ROUTE = "POST /chat/session"
CHAT_ROUTE = "POST /chat"

logger = Logger(service="vehibot")

StartSession = Callable[[str, RequestContext], str | None]
Answer = Callable[[str, str, RequestContext], WebReply | None]


def _response(status: int, body: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
        "body": json.dumps(body or {}, ensure_ascii=False),
    }


def _json_body(event: dict[str, Any]) -> dict[str, Any] | None:
    raw = event.get("body") or ""
    try:
        data = (
            base64.b64decode(raw, validate=True) if event.get("isBase64Encoded") else raw.encode()
        )
        if len(data) > MAX_BODY_BYTES:
            return None
        parsed = json.loads(data)
    except (binascii.Error, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _bearer(event: dict[str, Any]) -> str:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    value = headers.get("authorization", "")
    if not isinstance(value, str) or not value.lower().startswith("bearer "):
        return ""
    return value[7:].strip()


class WebChatApp:
    def __init__(self, start_session: StartSession, answer: Answer) -> None:
        self._start_session = start_session
        self._answer = answer

    def __call__(self, event: dict[str, Any]) -> dict[str, Any]:
        request_id = str(event.get("requestContext", {}).get("requestId", ""))
        route = str(event.get("routeKey", ""))
        log = {"action": "web_chat", "source": Source.WEB.value, "requestId": request_id}
        ctx = RequestContext(source=Source.WEB, request_id=request_id)
        try:
            if route == SESSION_ROUTE:
                return self._session(event, ctx)
            if route == CHAT_ROUTE:
                return self._chat(event, ctx)
        except Exception as exc:
            logger.error(
                "web chat failed",
                extra={**log, "errorType": type(exc).__name__, "stack": traceback.format_exc()},
            )
            return _response(500)
        return _response(404)

    def _session(self, event: dict[str, Any], ctx: RequestContext) -> dict[str, Any]:
        body = _json_body(event)
        code = body.get("code") if body else None
        if not isinstance(code, str) or not code.strip():
            return _response(400)
        token = self._start_session(code, ctx)
        return _response(200, {"token": token}) if token else _response(401)

    def _chat(self, event: dict[str, Any], ctx: RequestContext) -> dict[str, Any]:
        token = _bearer(event)
        if not token:
            return _response(401)
        body = _json_body(event)
        message = body.get("message") if body else None
        if not isinstance(message, str):
            return _response(400)
        reply = self._answer(token, message, ctx)
        return _response(200, {"reply": reply.text}) if reply else _response(401)


_app: WebChatApp | None = None


def _build() -> WebChatApp:
    wired = build_wiring(logger)
    return WebChatApp(
        StartWebSession(wired.logins, wired.clock, wired.logger),
        AnswerWebMessage(wired.logins, wired.owners, wired.engine, wired.logger),
    )


@logger.inject_lambda_context
def handler(event: dict[str, Any], context: LambdaContext) -> dict[str, Any]:
    global _app
    if _app is None:
        _app = _build()
    return _app(event)
