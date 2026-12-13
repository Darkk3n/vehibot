from app_fakes import NEW_OWNER, OWNER, FakeLogger

from vehibot.application.ports.context import RequestContext
from vehibot.application.use_cases.converse import ConverseRequest, ConverseResult
from vehibot.application.use_cases.handle_telegram_message import (
    ERROR_REPLY,
    WEB_NOT_REGISTERED,
    HandleTelegramMessage,
    TelegramMessage,
    is_web_command,
)
from vehibot.domain.entities.owner import Owner
from vehibot.domain.value_objects.enums import Source

CTX = RequestContext(source=Source.TELEGRAM, request_id="req-1", update_id=900)
MESSAGE = TelegramMessage(chat_id=42, sender_id=4242, text="¿qué carros tengo?")


class FakeOwners:
    def __init__(self, owner: Owner | None) -> None:
        self.owner = owner
        self.lookups: list[int] = []

    def find_by_telegram_id(self, telegram_id: int) -> Owner | None:
        self.lookups.append(telegram_id)
        return self.owner


class FakeOnce:
    def __init__(self) -> None:
        self.seen: set[int] = set()

    def first_time(self, update_id: int, ctx: RequestContext) -> bool:
        if update_id in self.seen:
            return False
        self.seen.add(update_id)
        return True


class FakeEngine:
    def __init__(self, result: ConverseResult | Exception) -> None:
        self.result = result
        self.calls: list[tuple[ConverseRequest, RequestContext]] = []

    def __call__(self, request: ConverseRequest, ctx: RequestContext) -> ConverseResult:
        self.calls.append((request, ctx))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeChannel:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[int, str]] = []
        self.fail = fail

    def send_text(self, chat_id: int, text: str) -> None:
        if self.fail:
            raise RuntimeError("telegram down")
        self.sent.append((chat_id, text))


def run(
    owner: Owner | None,
    engine: FakeEngine,
    channel: FakeChannel | None = None,
    once: FakeOnce | None = None,
    message: TelegramMessage = MESSAGE,
    issued: list[str] | None = None,
) -> tuple[FakeChannel, FakeLogger]:
    issued = issued if issued is not None else []

    def issue(owner_id: object, ctx: RequestContext) -> str:
        issued.append(str(owner_id))
        return "ABCD-EFGH"

    channel = channel or FakeChannel()
    logger = FakeLogger()
    handle = HandleTelegramMessage(
        FakeOwners(owner),  # type: ignore[arg-type]
        once or FakeOnce(),
        engine,
        channel,
        logger,
        issue,  # type: ignore[arg-type]
    )
    handle(message, CTX)
    return channel, logger


def test_known_owner_is_passed_to_the_engine_and_reply_sent() -> None:
    engine = FakeEngine(ConverseResult("Tienes el Vocho.", OWNER, 2))
    channel, logger = run(Owner(OWNER, "Ana"), engine)
    request, ctx = engine.calls[0]
    assert request == ConverseRequest(
        conversation_id="telegram#42",
        text=MESSAGE.text,
        owner_id=OWNER,
        owner_name="Ana",
        telegram_id=4242,
    )
    assert ctx.actor == OWNER and ctx.update_id == 900
    assert channel.sent == [(42, "Tienes el Vocho.")]
    level, _, fields = logger.records[-1]
    assert level == "INFO" and fields["userId"] == str(OWNER)


def test_unknown_sender_goes_to_the_engine_unregistered() -> None:
    engine = FakeEngine(ConverseResult("¡Listo, ya te registré!", NEW_OWNER, 1))
    channel, logger = run(None, engine)
    request, ctx = engine.calls[0]
    assert request.owner_id is None and request.telegram_id == 4242
    assert ctx.actor is None
    assert channel.sent == [(42, "¡Listo, ya te registré!")]
    assert logger.records[-1][2]["userId"] == str(NEW_OWNER)


def test_engine_failure_sends_an_apology_and_logs_without_the_message() -> None:
    channel, logger = run(Owner(OWNER, "Ana"), FakeEngine(RuntimeError("bedrock throttled")))
    assert channel.sent == [(42, ERROR_REPLY)]
    level, _, fields = logger.records[-1]
    assert level == "ERROR" and fields["errorType"] == "RuntimeError"
    assert "stack" in fields
    logged = " ".join(str(v) for _, _, f in logger.records for v in f.values())
    assert MESSAGE.text not in logged and "4242" not in logged


def test_send_failure_is_logged_and_never_raised() -> None:
    engine = FakeEngine(ConverseResult("hola", OWNER, 1))
    _, logger = run(Owner(OWNER, "Ana"), engine, FakeChannel(fail=True))
    assert [r[1] for r in logger.records] == ["message failed", "apology not sent"]


def test_redelivered_update_is_skipped() -> None:
    engine = FakeEngine(ConverseResult("hola", OWNER, 1))
    once = FakeOnce()
    channel, _ = run(Owner(OWNER, "Ana"), engine, once=once)
    channel, logger = run(Owner(OWNER, "Ana"), engine, once=once)
    assert len(engine.calls) == 1
    assert channel.sent == []
    assert logger.records[-1][1] == "duplicate delivery skipped"


def test_web_command_variants() -> None:
    assert is_web_command("/web")
    assert is_web_command("  /WEB@VehiBot ")
    assert not is_web_command("/webhook")
    assert not is_web_command("quiero la web")
    assert not is_web_command("")


def test_web_command_gives_a_code_without_the_model() -> None:
    engine = FakeEngine(ConverseResult("no", OWNER, 1))
    issued: list[str] = []
    channel, logger = run(
        Owner(OWNER, "Ana"), engine, message=TelegramMessage(42, 4242, "/web"), issued=issued
    )
    assert engine.calls == []
    assert issued == [str(OWNER)]
    assert channel.sent[0][0] == 42 and "ABCD-EFGH" in channel.sent[0][1]
    logged = " ".join(str(v) for _, m, f in logger.records for v in [m, *f.values()])
    assert "ABCD-EFGH" not in logged


def test_web_command_needs_registration() -> None:
    engine = FakeEngine(ConverseResult("no", OWNER, 1))
    issued: list[str] = []
    channel, _ = run(None, engine, message=TelegramMessage(42, 4242, "/web"), issued=issued)
    assert engine.calls == [] and issued == []
    assert channel.sent == [(42, WEB_NOT_REGISTERED)]
