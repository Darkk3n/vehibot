import hashlib
from datetime import datetime

from app_fakes import OWNER, FakeClock, FakeLogger

from vehibot.application.ports.context import RequestContext
from vehibot.application.use_cases.converse import ConverseRequest, ConverseResult
from vehibot.application.use_cases.web_access import (
    CODE_TTL,
    SESSION_TTL,
    AnswerWebMessage,
    IssueWebCode,
    StartWebSession,
    normalize_code,
)
from vehibot.domain.entities.owner import Owner
from vehibot.domain.value_objects.enums import Source
from vehibot.domain.value_objects.ids import UserId

CTX = RequestContext(source=Source.WEB, request_id="api-1")


class FakeLogins:
    def __init__(self) -> None:
        self.codes: dict[str, tuple[UserId, datetime, bool]] = {}
        self.sessions: dict[str, tuple[UserId, datetime]] = {}
        self.session_ctx: RequestContext | None = None

    def save_code(
        self, code_hash: str, owner_id: UserId, expires_at: datetime, ctx: RequestContext
    ) -> None:
        self.codes[code_hash] = (owner_id, expires_at, False)

    def consume_code(self, code_hash: str, ctx: RequestContext) -> UserId | None:
        entry = self.codes.get(code_hash)
        if entry is None or entry[2]:
            return None
        self.codes[code_hash] = (entry[0], entry[1], True)
        return entry[0]

    def save_session(
        self, token_hash: str, owner_id: UserId, expires_at: datetime, ctx: RequestContext
    ) -> None:
        self.sessions[token_hash] = (owner_id, expires_at)
        self.session_ctx = ctx

    def session_owner(self, token_hash: str) -> UserId | None:
        entry = self.sessions.get(token_hash)
        return entry[0] if entry else None


class FakeOwners:
    def get(self, owner_id: UserId) -> Owner | None:
        return Owner(OWNER, "Ana") if owner_id == OWNER else None


class FakeEngine:
    def __init__(self) -> None:
        self.calls: list[tuple[ConverseRequest, RequestContext]] = []

    def __call__(self, request: ConverseRequest, ctx: RequestContext) -> ConverseResult:
        self.calls.append((request, ctx))
        return ConverseResult("Tienes el Vocho.", request.owner_id, 1)


def sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def test_codes_are_normalized_forgivingly() -> None:
    assert normalize_code("abcd-efgh") == "ABCDEFGH"
    assert normalize_code(" oil1 2345 ") == "0111" + "2345"
    assert normalize_code("ABCD-EFG") is None
    assert normalize_code("ABCD-EFGU") is None  # U is not Crockford


def test_issued_code_is_stored_hashed_with_expiry() -> None:
    logins = FakeLogins()
    shown = IssueWebCode(logins, FakeClock())(OWNER, CTX)
    assert len(shown) == 9 and shown[4] == "-"
    code = shown.replace("-", "")
    owner, expires, used = logins.codes[sha(code)]
    assert (owner, used) == (OWNER, False)
    assert expires == FakeClock().now() + CODE_TTL
    assert code not in str(logins.codes)


def test_code_becomes_a_session_once() -> None:
    logins, logger = FakeLogins(), FakeLogger()
    shown = IssueWebCode(logins, FakeClock())(OWNER, CTX)
    start = StartWebSession(logins, FakeClock(), logger)
    token = start(shown.lower(), CTX)
    assert token and len(token) >= 43
    owner, expires = logins.sessions[sha(token)]
    assert owner == OWNER and expires == FakeClock().now() + SESSION_TTL
    assert logins.session_ctx is not None and logins.session_ctx.actor == OWNER
    assert start(shown, CTX) is None  # used
    assert start("nope", CTX) is None
    logged = " ".join(str(v) for _, m, f in logger.records for v in [m, *f.values()])
    assert token not in logged and shown not in logged


def test_web_message_runs_as_the_session_owner() -> None:
    logins, engine = FakeLogins(), FakeEngine()
    logins.sessions[sha("tok")] = (OWNER, FakeClock().now())
    answer = AnswerWebMessage(logins, FakeOwners(), engine, FakeLogger())  # type: ignore[arg-type]
    reply = answer("tok", "¿qué carros tengo?", CTX)
    assert reply is not None and reply.text == "Tienes el Vocho."
    request, ctx = engine.calls[0]
    assert request == ConverseRequest(
        conversation_id=f"web#{OWNER}", text="¿qué carros tengo?", owner_id=OWNER, owner_name="Ana"
    )
    assert request.telegram_id is None
    assert ctx.actor == OWNER and ctx.source is Source.WEB


def test_unknown_session_gets_none_and_never_reaches_the_engine() -> None:
    engine = FakeEngine()
    answer = AnswerWebMessage(FakeLogins(), FakeOwners(), engine, FakeLogger())  # type: ignore[arg-type]
    assert answer("forged", "hola", CTX) is None
    assert answer("", "hola", CTX) is None
    assert engine.calls == []
