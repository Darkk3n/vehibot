"""Placeholders keep sensitive values out of the model.

A tool that returns a plate gives the model `{{PLACA:1}}` instead. The engine keeps the sealed
value in a `PlaceholderVault` for the current request and reveals it only when the final reply
is about to be sent, so every reveal goes through `FieldCipher` (and its audit entry).
"""

import re
from dataclasses import dataclass

from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.security import FieldCipher
from vehibot.domain.value_objects.ids import UserId
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField

LABELS: dict[SensitiveField, str] = {
    SensitiveField.PLATE: "PLACA",
    SensitiveField.VIN: "VIN",
    SensitiveField.POLICY_NUMBER: "POLIZA",
    SensitiveField.REGISTRATION_NUMBER: "TARJETA",
}
UNAVAILABLE = "[dato no disponible]"
REDACTED = "[dato protegido]"

# Tolerates the spacing a model may add: {{ PLACA : 1 }}.
_TOKEN = re.compile(r"\{\{\s*([A-Z]+)\s*:\s*([A-Za-z0-9]+)\s*\}\}")


@dataclass(frozen=True, slots=True)
class _Held:
    sealed: SealedValue
    owner_id: UserId


class PlaceholderVault:
    """Per-request map from placeholder to sealed value. Never holds plaintext."""

    def __init__(self) -> None:
        self._held: dict[str, _Held] = {}
        self._by_ciphertext: dict[bytes, str] = {}
        self._counters: dict[str, int] = {}

    def hold(self, sealed: SealedValue, owner_id: UserId) -> str:
        """Return the placeholder for `sealed`; the same value always gets the same one."""
        existing = self._by_ciphertext.get(sealed.ciphertext)
        if existing is not None:
            return existing
        label = LABELS[sealed.kind]
        self._counters[label] = self._counters.get(label, 0) + 1
        token = f"{label}:{self._counters[label]}"
        self._held[token] = _Held(sealed, owner_id)
        self._by_ciphertext[sealed.ciphertext] = "{{" + token + "}}"
        return "{{" + token + "}}"

    def reveal_in(self, text: str, cipher: FieldCipher, ctx: RequestContext, purpose: str) -> str:
        """Replace known placeholders with their values (one audited reveal per value).
        Unknown ones, for example invented by the model, become `[dato no disponible]`."""
        revealed: dict[str, str] = {}

        def swap(match: re.Match[str]) -> str:
            token = f"{match.group(1)}:{match.group(2)}"
            held = self._held.get(token)
            if held is None:
                return UNAVAILABLE
            if token not in revealed:
                revealed[token] = cipher.reveal(held.sealed, held.owner_id, ctx, purpose)
            return revealed[token]

        return _TOKEN.sub(swap, text)


def strip_placeholders(text: str) -> str:
    """For places that must never reveal, such as logs or the reminders function."""
    return _TOKEN.sub(REDACTED, text)


def redact(text: str, values: list[str]) -> str:
    """Remove sensitive values the user typed (as the model copied them into tool arguments)
    before the turn is stored as conversation context. Case-insensitive; longest first."""
    for value in sorted({v for v in values if len(v.strip()) >= 3}, key=len, reverse=True):
        text = re.sub(re.escape(value.strip()), REDACTED, text, flags=re.IGNORECASE)
    return text
