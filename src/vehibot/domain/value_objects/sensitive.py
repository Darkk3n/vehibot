"""Sensitive values: validated in clear, stored only as ciphertext.

`repr` and `str` are redacted on purpose so a value never ends up in a log line,
an exception message or an LLM prompt by accident. Use `.reveal()` only at the
point where the value is sent to its owner.
"""

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar

from vehibot.domain.errors import DomainError

REDACTED = "***"


class SensitiveField(StrEnum):
    """Names of the encrypted attributes; also part of the encryption context."""

    PLATE = "plate"
    VIN = "vin"
    POLICY_NUMBER = "policy_number"
    REGISTRATION_NUMBER = "registration_number"


@dataclass(frozen=True, slots=True)
class _Sensitive:
    _value: str = field(repr=False)
    label: ClassVar[str] = "value"

    def __post_init__(self) -> None:
        object.__setattr__(self, "_value", self._normalize(self._value))

    @classmethod
    def _normalize(cls, raw: str) -> str:
        raise NotImplementedError

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return f"{type(self).__name__}({REDACTED})"

    def __str__(self) -> str:
        return REDACTED


def _clean(raw: object, label: str) -> str:
    if not isinstance(raw, str):
        raise DomainError(f"{label} must be text")
    return re.sub(r"[\s\-.]", "", raw).upper()


@dataclass(frozen=True, slots=True, repr=False)
class Plate(_Sensitive):
    """Mexican license plate: 5 to 8 letters and digits once spaces and dashes are removed."""

    label: ClassVar[str] = "plate"

    @classmethod
    def _normalize(cls, raw: str) -> str:
        value = _clean(raw, cls.label)
        if not re.fullmatch(r"[A-Z0-9]{5,8}", value):
            raise DomainError("Plate must have 5 to 8 letters or digits")
        return value


@dataclass(frozen=True, slots=True, repr=False)
class Vin(_Sensitive):
    """ISO 3779 VIN: 17 characters, never I, O or Q."""

    label: ClassVar[str] = "VIN"

    @classmethod
    def _normalize(cls, raw: str) -> str:
        value = _clean(raw, cls.label)
        if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", value):
            raise DomainError("VIN must have 17 characters and no I, O or Q")
        return value

    @property
    def last4(self) -> str:
        """The only part of the VIN that is stored in clear (`vin_last4`)."""
        return self._value[-4:]


@dataclass(frozen=True, slots=True, repr=False)
class PolicyNumber(_Sensitive):
    label: ClassVar[str] = "policy number"

    @classmethod
    def _normalize(cls, raw: str) -> str:
        if not isinstance(raw, str):
            raise DomainError("Policy number must be text")
        value = raw.strip().upper()
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9\-/ ]{2,39}", value):
            raise DomainError("Policy number must have 3 to 40 letters, digits, '-' or '/'")
        return value


@dataclass(frozen=True, slots=True, repr=False)
class RegistrationNumber(_Sensitive):
    """Folio of the tarjeta de circulación."""

    label: ClassVar[str] = "registration number"

    @classmethod
    def _normalize(cls, raw: str) -> str:
        value = _clean(raw, cls.label)
        if not re.fullmatch(r"[A-Z0-9]{4,30}", value):
            raise DomainError("Registration number must have 4 to 30 letters or digits")
        return value


@dataclass(frozen=True, slots=True)
class SealedValue:
    """Ciphertext of a sensitive field, as produced by the FieldCipher port."""

    kind: SensitiveField
    ciphertext: bytes = field(repr=False)

    def __post_init__(self) -> None:
        if not self.ciphertext:
            raise DomainError("Sealed value cannot be empty")

    def __repr__(self) -> str:
        return f"SealedValue({self.kind}, {len(self.ciphertext)} bytes)"
