"""Runs a tool call from the model: validate arguments, check the caller, call the use case.

Nothing the model sends is trusted. The owner comes from `ToolCallContext`, never from the
arguments, and every failure becomes an error result the model can explain to the user.
"""

from collections.abc import Mapping, Sequence

from vehibot.application.errors import (
    AlreadyExistsError,
    ApplicationError,
    NotFoundError,
    VersionConflictError,
)
from vehibot.application.ports.conversation import ToolSpec
from vehibot.application.tools.base import (
    Handler,
    ToolArgumentError,
    ToolCallContext,
    ToolDefinition,
    ToolOutcome,
)
from vehibot.application.tools.catalog import TOOLS
from vehibot.domain.errors import DomainError

NOT_REGISTERED = "El usuario aún no está registrado. Pide su nombre y usa registrar_usuario."


class ToolRegistry:
    def __init__(
        self,
        handlers: Mapping[str, Handler],
        definitions: Sequence[ToolDefinition] = TOOLS,
    ) -> None:
        known = {d.spec.name for d in definitions}
        unknown = set(handlers) - known
        if unknown:
            raise ValueError(f"Handlers for unknown tools: {sorted(unknown)}")
        self._definitions = {d.spec.name: d for d in definitions if d.spec.name in handlers}
        self._handlers = dict(handlers)

    def specs(self, registered: bool) -> list[ToolSpec]:
        """Before registration the model only sees the tools that don't need an owner."""
        return [d.spec for d in self._definitions.values() if registered or not d.requires_owner]

    def sensitive_values(self, name: str, arguments: Mapping[str, object]) -> list[str]:
        definition = self._definitions.get(name)
        if definition is None:
            return []
        return [
            value
            for key in definition.sensitive_args
            if isinstance(value := arguments.get(key), str) and value.strip()
        ]

    def execute(
        self, name: str, arguments: Mapping[str, object], call: ToolCallContext
    ) -> ToolOutcome:
        definition = self._definitions.get(name)
        if definition is None:
            return ToolOutcome.error(f"La herramienta '{name}' no existe")
        if definition.requires_owner and call.owner_id is None:
            return ToolOutcome.error(NOT_REGISTERED)
        try:
            command = definition.parse(arguments)
        except (ToolArgumentError, DomainError) as exc:
            # Domain messages never contain the rejected value (see domain/errors.py).
            return ToolOutcome.error(str(exc))
        try:
            return self._handlers[name](command, call)
        except NotFoundError:
            return ToolOutcome.error("No hay registro de eso para este usuario")
        except VersionConflictError:
            return ToolOutcome.error("El dato cambió mientras se guardaba; intenta de nuevo")
        except AlreadyExistsError:
            return ToolOutcome.error("Eso ya estaba registrado")
        except (ApplicationError, DomainError) as exc:
            return ToolOutcome.error(str(exc))
