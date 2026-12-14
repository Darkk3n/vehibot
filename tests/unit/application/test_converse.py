from app_fakes import CTX, NEW_OWNER, OWNER, FakeCipher, FakeClock, FakeLlm, FakeLogger, FakeStore

from vehibot.application.ports.conversation import (
    ChatMessage,
    ChatTurn,
    LlmReply,
    TextPart,
    ToolResult,
    ToolUse,
)
from vehibot.application.tools.base import ToolCallContext, ToolOutcome
from vehibot.application.tools.catalog import GetVehicle, RegisterOwner
from vehibot.application.tools.registry import ToolRegistry
from vehibot.application.use_cases.converse import (
    FALLBACK_REPLY,
    TEXT_ONLY_REPLY,
    TOO_LONG_REPLY,
    Converse,
    ConverseRequest,
    clean_reply,
)
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField


def text_reply(text: str) -> LlmReply:
    return LlmReply(ChatMessage.assistant_text(text), "end_turn")


def tool_reply(name: str, args: dict[str, object], use_id: str = "t1") -> LlmReply:
    return LlmReply(ChatMessage("assistant", (ToolUse(use_id, name, args),)), "tool_use")


def get_vehicle(command: object, call: ToolCallContext) -> ToolOutcome:
    assert isinstance(command, GetVehicle)
    assert call.owner_id is not None
    plate = SealedValue(SensitiveField.PLATE, b"ct:ABC123D")
    return ToolOutcome.ok(alias=command.alias, placa=call.vault.hold(plate, call.owner_id))


def register_owner(command: object, call: ToolCallContext) -> ToolOutcome:
    assert isinstance(command, RegisterOwner)
    return ToolOutcome({"nombre": command.display_name}, registered_owner=NEW_OWNER)


def build(
    llm: FakeLlm, store: FakeStore | None = None, **handlers: object
) -> tuple[Converse, FakeStore, FakeCipher, FakeLogger]:
    store = store or FakeStore()
    cipher, logger = FakeCipher(), FakeLogger()
    tools = ToolRegistry(handlers)  # type: ignore[arg-type]
    return Converse(llm, tools, store, cipher, FakeClock(), logger), store, cipher, logger


def ask(text: str, owner: object = OWNER, name: str | None = "Gera") -> ConverseRequest:
    return ConverseRequest("chat-1", text, owner, name)  # type: ignore[arg-type]


def test_tool_round_trip_reveals_only_at_the_end() -> None:
    llm = FakeLlm(
        [
            tool_reply("consultar_vehiculo", {"alias": "Vocho"}),
            text_reply("La placa del Vocho es {{PLACA:1}}."),
        ]
    )
    engine, store, cipher, logger = build(llm, consultar_vehiculo=get_vehicle)

    result = engine(ask("¿Cuál es la placa del Vocho?"), CTX)

    assert result.text == "La placa del Vocho es ABC123D."
    # The model got the placeholder, never the value.
    sent = llm.calls[1][1][-1]
    assert sent.parts == (ToolResult("t1", {"alias": "Vocho", "placa": "{{PLACA:1}}"}),)
    assert "ABC123D" not in str(llm.calls)
    # Stored context keeps the placeholder; one audited reveal.
    assert store.turns["chat-1"][-1] == ChatTurn(
        "assistant", "La placa del Vocho es [dato guardado]."
    )
    assert cipher.reveals == [("plate", OWNER, "reply")]
    fields = logger.records[-1][2]
    assert fields["tools"] == "consultar_vehiculo" and fields["rounds"] == 2
    assert "Vocho" not in str(logger.records)  # no message content in logs


def test_sensitive_values_typed_by_the_user_are_not_stored() -> None:
    def save(command: object, call: ToolCallContext) -> ToolOutcome:
        return ToolOutcome.ok(guardado=True)

    llm = FakeLlm(
        [
            tool_reply(
                "guardar_poliza",
                {
                    "alias": "Vocho",
                    "aseguradora": "GNP",
                    "numero": "POL-778899",
                    "inicio": "2026-01-01",
                    "fin": "2027-01-01",
                },
            ),
            text_reply("Listo, guardé la póliza POL-778899."),
        ]
    )
    engine, store, _, _ = build(llm, guardar_poliza=save)
    engine(ask("Mi póliza del Vocho es la pol-778899 de GNP, del 1 de enero a 2027"), CTX)
    stored = [t.text for t in store.turns["chat-1"]]
    assert all("778899" not in t and "[dato guardado]" in t for t in stored)


def test_reply_never_echoes_a_sensitive_value_the_user_just_typed() -> None:
    def register(command: object, call: ToolCallContext) -> ToolOutcome:
        return ToolOutcome.ok(guardado=True, alias="Taos")

    llm = FakeLlm(
        [
            tool_reply(
                "registrar_vehiculo",
                {
                    "alias": "Taos",
                    "marca": "VW",
                    "modelo": "Taos",
                    "anio": 2024,
                    "placa": "abc-123-a",
                },  # fmt: skip
            ),
            text_reply("¡Listo! Registré tu **Taos** con la placa **ABC123A**."),
        ]
    )
    engine, _, cipher, _ = build(llm, registrar_vehiculo=register)
    result = engine(ask("Registra mi Taos 2024, placas abc-123-a"), CTX)
    assert "123" not in result.text and "[dato guardado]" in result.text
    assert cipher.reveals == []  # nothing was decrypted to build this reply


def test_a_value_the_user_asked_to_see_is_still_revealed() -> None:
    llm = FakeLlm(
        [
            tool_reply("consultar_vehiculo", {"alias": "Vocho"}),
            text_reply("La placa del Vocho es {{PLACA:1}}."),
        ]
    )
    engine, _, _, _ = build(llm, consultar_vehiculo=get_vehicle)
    assert engine(ask("¿Cuál es la placa del Vocho?"), CTX).text == "La placa del Vocho es ABC123D."


def test_registration_mid_conversation_unlocks_tools() -> None:
    llm = FakeLlm(
        [
            tool_reply("registrar_usuario", {"nombre": "Ana"}),
            text_reply("¡Listo, Ana! ¿Registramos tu primer vehículo?"),
        ]
    )
    engine, _, _, _ = build(
        llm, registrar_usuario=register_owner, listar_vehiculos=lambda c, x: ToolOutcome.ok()
    )
    result = engine(ask("Me llamo Ana", owner=None, name=None), CTX)
    assert result.owner_id == NEW_OWNER
    assert llm.calls[0][2] == ["registrar_usuario"]
    assert set(llm.calls[1][2]) == {"registrar_usuario", "listar_vehiculos"}
    assert "name is Ana" in llm.calls[1][0]


def test_runaway_tool_loop_falls_back() -> None:
    llm = FakeLlm([tool_reply("listar_vehiculos", {}, f"t{i}") for i in range(10)])
    engine, store, _, _ = build(llm, listar_vehiculos=lambda c, x: ToolOutcome.ok(vehiculos=[]))
    result = engine(ask("hola"), CTX)
    assert result.text == FALLBACK_REPLY
    assert len(llm.calls) == 5  # MAX_TOOL_ROUNDS + the final attempt
    assert "can't use more tools" in llm.calls[-1][0]
    assert "can't use more tools" not in llm.calls[-2][0]


def test_last_round_reports_what_was_done() -> None:
    replies = [tool_reply("listar_vehiculos", {}, f"t{i}") for i in range(4)]
    llm = FakeLlm([*replies, text_reply("Ya registré lo que pude.")])
    engine, _, _, _ = build(llm, listar_vehiculos=lambda c, x: ToolOutcome.ok(vehiculos=[]))
    assert engine(ask("hola"), CTX).text == "Ya registré lo que pude."


def test_empty_message_gets_a_text_only_reply() -> None:
    llm = FakeLlm([])
    engine, _, _, _ = build(llm)
    assert engine(ask("   "), CTX).text == TEXT_ONLY_REPLY
    assert llm.calls == []


def test_history_is_trimmed_and_alternates() -> None:
    old = (
        [ChatTurn("assistant", "huérfano")]
        + [ChatTurn("user" if i % 2 == 0 else "assistant", f"m{i}") for i in range(10)]
        + [ChatTurn("user", "sin respuesta")]
    )
    llm = FakeLlm([text_reply("ok")])
    engine, _, _, _ = build(llm, FakeStore(old))
    engine(ask("nuevo"), CTX)
    messages = llm.calls[0][1]
    roles = [m.role for m in messages]
    assert roles[0] == "user" and roles[-1] == "user"
    assert all(a != b for a, b in zip(roles, roles[1:], strict=False))
    assert messages[-1].text == "nuevo"
    assert "huérfano" not in str(messages)


def test_long_messages_are_refused_without_calling_the_model() -> None:
    llm = FakeLlm([])
    engine, _, _, _ = build(llm)
    assert engine(ask("x" * 5000), CTX).text == TOO_LONG_REPLY
    assert llm.calls == []


def test_clean_reply_removes_reasoning_and_wrappers() -> None:
    raw = "<thinking>pienso</thinking>\n<response to user> ¡Listo! </response>"
    assert clean_reply(raw) == "¡Listo!"
    assert clean_reply("<thinking>sin cerrar") == ""
    msg = ChatMessage("assistant", (TextPart("a"), ToolUse("1", "x"), TextPart("b")))
    assert msg.text == "ab" and len(msg.tool_uses) == 1


def test_context_save_conflict_still_returns_the_reply() -> None:
    from vehibot.application.errors import VersionConflictError

    class ConflictStore(FakeStore):
        def append(self, conversation_id: str, turns: object, ctx: object) -> None:  # type: ignore[override]
            raise VersionConflictError("changed")

    engine, _, _, logger = build(FakeLlm([text_reply("Listo.")]), ConflictStore())
    assert engine(ask("hola"), CTX).text == "Listo."
    assert any(r[0] == "WARNING" and r[1] == "context not saved" for r in logger.records)
