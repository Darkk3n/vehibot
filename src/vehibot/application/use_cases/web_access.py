"""Web chat access: one-time code from Telegram -> session token -> chat as that owner.

Codes are 8 Crockford base32 characters (40 bits), valid 10 minutes and usable once. Tokens
are 256-bit random values, valid 12 hours. Both are stored only as SHA-256 hashes. The owner
of a web request always comes from the session, never from the request body or the model.
"""

import hashlib
import secrets
import time
from dataclasses import dataclass, replace
from datetime import timedelta

from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.repositories import OwnerRepository
from vehibot.application.ports.system import AppLogger, Clock
from vehibot.application.ports.web_login import WebLoginStore
from vehibot.application.use_cases.converse import ConverseRequest
from vehibot.application.use_cases.handle_telegram_message import Engine
from vehibot.domain.value_objects.ids import UserId

CODE_TTL = timedelta(minutes=10)
SESSION_TTL = timedelta(hours=12)
CODE_LENGTH = 8
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
# Crockford decoding: forgiving of the letters people confuse with digits.
_TYPO = str.maketrans({"I": "1", "L": "1", "O": "0"})


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def normalize_code(raw: str) -> str | None:
    code = "".join(raw.split()).replace("-", "").upper().translate(_TYPO)
    if len(code) != CODE_LENGTH or any(c not in _CROCKFORD for c in code):
        return None
    return code


def format_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


class IssueWebCode:
    def __init__(self, store: WebLoginStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    def __call__(self, owner_id: UserId, ctx: RequestContext) -> str:
        """A new code, formatted for the user (XXXX-XXXX)."""
        code = "".join(secrets.choice(_CROCKFORD) for _ in range(CODE_LENGTH))
        self._store.save_code(_hash(code), owner_id, self._clock.now() + CODE_TTL, ctx)
        return format_code(code)


class StartWebSession:
    def __init__(self, store: WebLoginStore, clock: Clock, logger: AppLogger) -> None:
        self._store = store
        self._clock = clock
        self._logger = logger

    def __call__(self, raw_code: str, ctx: RequestContext) -> str | None:
        """A session token, or None if the code is wrong, expired or already used."""
        code = normalize_code(raw_code)
        owner_id = self._store.consume_code(_hash(code), ctx) if code else None
        if owner_id is None:
            self._logger.warning(
                "web login rejected",
                action="web_login",
                source=ctx.source.value,
                requestId=ctx.request_id,
            )
            return None
        token = secrets.token_urlsafe(32)
        self._store.save_session(
            _hash(token), owner_id, self._clock.now() + SESSION_TTL, replace(ctx, actor=owner_id)
        )
        self._logger.info(
            "web session started",
            action="web_login",
            userId=str(owner_id),
            source=ctx.source.value,
            requestId=ctx.request_id,
        )
        return token


@dataclass(frozen=True, slots=True)
class WebReply:
    text: str


class AnswerWebMessage:
    def __init__(
        self,
        store: WebLoginStore,
        owners: OwnerRepository,
        engine: Engine,
        logger: AppLogger,
    ) -> None:
        self._store = store
        self._owners = owners
        self._engine = engine
        self._logger = logger

    def __call__(self, token: str, text: str, ctx: RequestContext) -> WebReply | None:
        """None means the session is unknown or expired (the page asks for a new code)."""
        started = time.monotonic()
        owner_id = self._store.session_owner(_hash(token)) if token else None
        owner = self._owners.get(owner_id) if owner_id else None
        if owner is None:
            return None
        ctx = replace(ctx, actor=owner.user_id)
        result = self._engine(
            ConverseRequest(
                conversation_id=f"web#{owner.user_id}",
                text=text,
                owner_id=owner.user_id,
                owner_name=owner.display_name,
            ),
            ctx,
        )
        self._logger.info(
            "web message answered",
            action="web_chat",
            userId=str(owner.user_id),
            source=ctx.source.value,
            requestId=ctx.request_id,
            durationMs=round((time.monotonic() - started) * 1000),
        )
        return WebReply(result.text)
