import re
from datetime import date

import pytest
from app_fakes import CTX, OWNER

from vehibot.application.errors import NotFoundError
from vehibot.application.placeholders import PlaceholderVault
from vehibot.application.tools.base import ToolCallContext, ToolOutcome
from vehibot.application.tools.catalog import (
    MAINTENANCE_KINDS,
    TOOLS,
    GetHistory,
    GetVehicle,
    LogService,
    RegisterVehicle,
    SetPlan,
)
from vehibot.application.tools.registry import NOT_REGISTERED, ToolRegistry
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.measures import Kilometers

BY_NAME = {t.spec.name: t for t in TOOLS}


def call(owner: object = OWNER) -> ToolCallContext:
    return ToolCallContext(request=CTX, owner_id=owner, vault=PlaceholderVault())  # type: ignore[arg-type]


def echo(command: object, ctx: ToolCallContext) -> ToolOutcome:
    return ToolOutcome.ok(command=type(command).__name__)


def all_echo() -> ToolRegistry:
    return ToolRegistry({name: echo for name in BY_NAME})


# --- schemas -------------------------------------------------------------------------------


def test_names_are_unique_and_valid_for_bedrock() -> None:
    names = [t.spec.name for t in TOOLS]
    assert len(names) == len(set(names))
    assert all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", n) for n in names)


@pytest.mark.parametrize("tool", TOOLS, ids=lambda t: t.spec.name)
def test_schema_is_a_well_formed_object(tool: object) -> None:
    schema = tool.spec.input_schema  # type: ignore[attr-defined]
    assert schema["type"] == "object"
    props = schema["properties"]
    assert set(schema["required"]) <= set(props)
    assert all(p["type"] in {"string", "integer", "number"} for p in props.values())
    assert tool.spec.description  # type: ignore[attr-defined]
    assert set(tool.sensitive_args) <= set(props)  # type: ignore[attr-defined]


def test_every_maintenance_kind_has_a_spanish_name() -> None:
    assert set(MAINTENANCE_KINDS.values()) == set(MaintenanceKind)


def test_only_registration_works_without_an_owner() -> None:
    assert [t.spec.name for t in TOOLS if not t.requires_owner] == ["registrar_usuario"]


# --- parsing -------------------------------------------------------------------------------


def test_register_vehicle_parses_and_normalizes() -> None:
    cmd = BY_NAME["registrar_vehiculo"].parse(
        {
            "alias": " Vocho ",
            "marca": "VW",
            "modelo": "Sedán",
            "anio": "2001",
            "km": "85,300",
            "placa": "abc-123-d",
        }
    )
    assert isinstance(cmd, RegisterVehicle)
    assert cmd.alias == "Vocho" and cmd.year == 2001
    assert cmd.odometer == Kilometers(85_300)
    assert cmd.plate is not None and cmd.plate.reveal() == "ABC123D"
    assert "ABC" not in repr(cmd)  # sensitive values stay redacted


def test_log_service_maps_spanish_kind_and_cost() -> None:
    cmd = BY_NAME["registrar_servicio"].parse(
        {
            "alias": "Vocho",
            "fecha": "2026-12-11",
            "descripcion": "Cambio de aceite",
            "tipo": "cambio_aceite",
            "km": 85300,
            "costo": "1,250.50",
        }
    )
    assert isinstance(cmd, LogService)
    assert cmd.kind is MaintenanceKind.OIL_CHANGE
    assert cmd.occurred_on == date(2026, 12, 11)
    assert cmd.cost is not None and str(cmd.cost.amount) == "1250.50"


def test_non_numeric_cost_is_an_error_result() -> None:
    args = {"alias": "V", "fecha": "2026-12-11", "descripcion": "x", "costo": "mil pesos"}
    outcome = all_echo().execute("registrar_servicio", args, call())
    assert outcome.is_error and "costo" in str(outcome.content["error"])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ([], None),
        (["Placa"], frozenset({"placa"})),
        ("placa, vin", frozenset({"placa", "vin"})),
    ],
)
def test_get_vehicle_fields_accept_a_list_or_a_string(raw: object, expected: object) -> None:
    args: dict[str, object] = {"alias": "Vocho"}
    if raw is not None:
        args["campos"] = raw
    cmd = BY_NAME["consultar_vehiculo"].parse(args)
    assert isinstance(cmd, GetVehicle) and cmd.fields == expected


def test_history_limit_is_clamped() -> None:
    cmd = BY_NAME["consultar_historial"].parse({"alias": "Vocho", "limite": 500})
    assert isinstance(cmd, GetHistory) and cmd.limit == 20


def test_plan_needs_km_or_months() -> None:
    cmd = BY_NAME["configurar_mantenimiento"].parse(
        {"alias": "Vocho", "tipo": "bateria", "cada_meses": 36}
    )
    assert isinstance(cmd, SetPlan) and cmd.interval.months == 36
    outcome = all_echo().execute(
        "configurar_mantenimiento", {"alias": "V", "tipo": "bateria"}, call()
    )
    assert outcome.is_error


@pytest.mark.parametrize(
    ("tool", "args", "fragment"),
    [
        ("registrar_vehiculo", {"alias": "V", "marca": "VW", "modelo": "S"}, "anio"),
        (
            "registrar_servicio",
            {"alias": "V", "fecha": "11/12/2026", "descripcion": "x"},
            "AAAA-MM-DD",
        ),
        (
            "registrar_servicio",
            {"alias": "V", "fecha": "2026-12-11", "descripcion": "x", "tipo": "lavado"},
            "cambio_aceite",
        ),
        ("actualizar_kilometraje", {"alias": "V", "km": True}, "entero"),
        ("actualizar_kilometraje", {"alias": "V", "km": -5}, "Kilometers"),
        (
            "registrar_vehiculo",
            {"alias": "V", "marca": "VW", "modelo": "S", "anio": 2001, "placa": "X"},
            "Plate",
        ),
    ],
)
def test_bad_arguments_become_error_results(
    tool: str, args: dict[str, object], fragment: str
) -> None:
    outcome = all_echo().execute(tool, args, call())
    assert outcome.is_error
    assert fragment in str(outcome.content["error"])


def test_rejected_sensitive_value_is_not_echoed() -> None:
    outcome = all_echo().execute(
        "registrar_vehiculo",
        {"alias": "V", "marca": "VW", "modelo": "S", "anio": 2001, "placa": "ZZ"},
        call(),
    )
    assert "ZZ" not in str(outcome.content)


# --- registry ------------------------------------------------------------------------------


def test_unregistered_user_only_sees_and_runs_registration() -> None:
    registry = all_echo()
    assert [s.name for s in registry.specs(registered=False)] == ["registrar_usuario"]
    assert len(registry.specs(registered=True)) == len(TOOLS)
    outcome = registry.execute("listar_vehiculos", {}, call(owner=None))
    assert outcome.content == {"error": NOT_REGISTERED}
    assert not registry.execute("registrar_usuario", {"nombre": "Ana"}, call(None)).is_error


def test_unknown_tool_and_unbound_tool() -> None:
    registry = ToolRegistry({"listar_vehiculos": echo})
    assert registry.execute("borrar_todo", {}, call()).is_error
    assert registry.execute("registrar_vehiculo", {}, call()).is_error
    assert [s.name for s in registry.specs(True)] == ["listar_vehiculos"]
    with pytest.raises(ValueError, match="unknown"):
        ToolRegistry({"borrar_todo": echo})


def test_handler_errors_become_error_results() -> None:
    def missing(command: object, ctx: ToolCallContext) -> ToolOutcome:
        raise NotFoundError("vehicle")

    outcome = ToolRegistry({"consultar_vehiculo": missing}).execute(
        "consultar_vehiculo", {"alias": "Vocho"}, call()
    )
    assert outcome.is_error and "No hay registro" in str(outcome.content["error"])


def test_sensitive_values_are_collected_for_redaction() -> None:
    values = all_echo().sensitive_values(
        "guardar_poliza", {"alias": "V", "numero": "POL-778899", "aseguradora": "GNP"}
    )
    assert values == ["POL-778899"]
    assert all_echo().sensitive_values("listar_vehiculos", {"numero": "x"}) == []
