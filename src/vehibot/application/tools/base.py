"""Shared types for the tools the model may call. A tool = JSON schema + argument parser +
handler (a use case). The model only ever reaches the database through these."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any

from vehibot.application.placeholders import PlaceholderVault
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import ToolSpec
from vehibot.domain.value_objects.ids import UserId


class ToolArgumentError(ValueError):
    """The model sent arguments that don't fit the schema. Sent back so it can ask the user."""


@dataclass(frozen=True, slots=True)
class ToolCallContext:
    """Built by the engine, never by the model. `owner_id` comes from the authenticated
    message (or from a registration earlier in the same request)."""

    request: RequestContext
    owner_id: UserId | None
    vault: PlaceholderVault
    telegram_id: int | None = None  # only for registration; never logged or returned


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    content: Mapping[str, object]
    is_error: bool = False
    registered_owner: UserId | None = None  # set only by the registration tool

    @classmethod
    def ok(cls, **content: object) -> "ToolOutcome":
        return cls(content)

    @classmethod
    def error(cls, message: str) -> "ToolOutcome":
        return cls({"error": message}, is_error=True)


Handler = Callable[[Any, ToolCallContext], ToolOutcome]
Parser = Callable[[Mapping[str, object]], object]


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    spec: ToolSpec
    parse: Parser
    requires_owner: bool = True
    sensitive_args: tuple[str, ...] = field(default_factory=tuple)


# --- argument readers: strict, with messages the model can act on ---------------------------


def text(args: Mapping[str, object], key: str, *, max_len: int = 200) -> str:
    value = optional_text(args, key, max_len=max_len)
    if value is None:
        raise ToolArgumentError(f"Falta '{key}'")
    return value


def optional_text(args: Mapping[str, object], key: str, *, max_len: int = 200) -> str | None:
    value = args.get(key)
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ToolArgumentError(f"'{key}' debe ser texto")
    value = " ".join(value.split())
    if not value:
        return None
    if len(value) > max_len:
        raise ToolArgumentError(f"'{key}' es demasiado largo (máximo {max_len})")
    return value


def integer(args: Mapping[str, object], key: str) -> int:
    value = optional_integer(args, key)
    if value is None:
        raise ToolArgumentError(f"Falta '{key}'")
    return value


def optional_integer(args: Mapping[str, object], key: str) -> int | None:
    value = args.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ToolArgumentError(f"'{key}' debe ser un número entero")
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        cleaned = value.replace(",", "").replace(" ", "")
        if cleaned.isdigit():
            return int(cleaned)
    if isinstance(value, int):
        return value
    raise ToolArgumentError(f"'{key}' debe ser un número entero")


def day(args: Mapping[str, object], key: str) -> date:
    value = optional_day(args, key)
    if value is None:
        raise ToolArgumentError(f"Falta '{key}' (AAAA-MM-DD)")
    return value


def optional_day(args: Mapping[str, object], key: str) -> date | None:
    value = optional_text(args, key, max_len=10)
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ToolArgumentError(f"'{key}' debe ser una fecha AAAA-MM-DD") from exc


def choice[E: Enum](args: Mapping[str, object], key: str, options: Mapping[str, E]) -> E:
    value = optional_choice(args, key, options)
    if value is None:
        raise ToolArgumentError(f"Falta '{key}'")
    return value


def optional_choice[E: Enum](
    args: Mapping[str, object], key: str, options: Mapping[str, E]
) -> E | None:
    value = optional_text(args, key, max_len=40)
    if value is None:
        return None
    try:
        return options[value.lower()]
    except KeyError as exc:
        allowed = ", ".join(options)
        raise ToolArgumentError(f"'{key}' debe ser uno de: {allowed}") from exc
