from datetime import date

from app_fakes import CTX, OWNER, FakeCipher

from vehibot.application.errors import ApplicationError
from vehibot.application.formatting import format_date, format_km, format_long_date
from vehibot.application.placeholders import (
    REDACTED,
    UNAVAILABLE,
    PlaceholderVault,
    redact,
    strip_placeholders,
)
from vehibot.application.ports.context import RequestContext
from vehibot.application.prompts import build_system_prompt
from vehibot.domain.value_objects.ids import UserId
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField


def sealed(kind: SensitiveField, plain: str) -> SealedValue:
    return SealedValue(kind, f"ct:{plain}".encode())


def test_vault_gives_stable_placeholders_per_value() -> None:
    vault = PlaceholderVault()
    plate = sealed(SensitiveField.PLATE, "ABC123D")
    assert vault.hold(plate, OWNER) == "{{PLACA:1}}"
    assert vault.hold(plate, OWNER) == "{{PLACA:1}}"
    assert vault.hold(sealed(SensitiveField.PLATE, "XYZ987"), OWNER) == "{{PLACA:2}}"
    assert vault.hold(sealed(SensitiveField.VIN, "V"), OWNER) == "{{VIN:1}}"


def test_reveal_swaps_known_audits_once_and_blanks_unknown() -> None:
    vault = PlaceholderVault()
    token = vault.hold(sealed(SensitiveField.PLATE, "ABC123D"), OWNER)
    cipher = FakeCipher()
    text = f"Tu placa es {token}. Repito: {{{{ PLACA : 1 }}}}. Otra: {{{{PLACA:9}}}}"
    out = vault.reveal_in(text, cipher, CTX, "reply")
    assert out == f"Tu placa es ABC123D. Repito: ABC123D. Otra: {UNAVAILABLE}"
    assert cipher.reveals == [("plate", OWNER, "reply")]


class _BrokenCipher(FakeCipher):
    def reveal(
        self, sealed: SealedValue, owner_id: UserId, ctx: RequestContext, purpose: str
    ) -> str:
        if sealed.kind is SensitiveField.PLATE:
            raise ApplicationError("unreadable")
        return super().reveal(sealed, owner_id, ctx, purpose)


def test_unreadable_value_does_not_lose_the_rest_of_the_reply() -> None:
    vault = PlaceholderVault()
    plate = vault.hold(sealed(SensitiveField.PLATE, "ABC123D"), OWNER)
    policy = vault.hold(sealed(SensitiveField.POLICY_NUMBER, "POL-1"), OWNER)
    out = vault.reveal_in(f"{plate} / {policy}", _BrokenCipher(), CTX, "reply")
    assert out == f"{UNAVAILABLE} / POL-1"


def test_strip_and_redact() -> None:
    assert strip_placeholders("placa {{PLACA:1}}") == f"placa {REDACTED}"
    text = "Mi placa es abc-123-d y la póliza POL-1"
    assert (
        redact(text, ["ABC-123-D", "POL-1", "  "])
        == f"Mi placa es {REDACTED} y la póliza {REDACTED}"
    )


def test_redact_ignores_separators_and_case() -> None:
    text = "placa abc-123-d, vin 3vw 1k12 34m567 890, otra ABC 123 D"
    out = redact(text, ["ABC123D", "3VW1K1234M567890"])
    assert out == f"placa {REDACTED}, vin {REDACTED}, otra {REDACTED}"


def test_mexican_date_formats() -> None:
    assert format_date(date(2026, 12, 20)) == "20 de diciembre de 2026"
    assert format_long_date(date(2026, 12, 12)) == "sábado 12 de diciembre de 2026"
    assert format_km(85300) == "85,300 km"


def test_prompt_has_today_rules_and_registration_state() -> None:
    unregistered = build_system_prompt(date(2026, 12, 12), None)
    assert "sábado 12 de diciembre de 2026" in unregistered
    assert "{{PLACA:1}}" in unregistered
    assert "registrar_usuario" in unregistered
    registered = build_system_prompt(date(2026, 12, 12), "Gera {x}")
    assert "The user's name is Gera {x}" in registered
    assert "registrar_usuario" not in registered
