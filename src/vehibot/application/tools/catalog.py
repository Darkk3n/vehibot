"""The tools the model can call: JSON schemas (Spanish, as the model talks to Mexican users)
and the typed commands their arguments become. Handlers (use cases) are bound in
`ToolRegistry`; the schemas here don't depend on how data is stored.

Dates travel as AAAA-MM-DD. Sensitive values (plate, VIN, policy and registration numbers)
arrive in clear because the user typed them; the use case seals them right away, and the
engine removes them from the stored conversation (`sensitive_args`).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import InvalidOperation

from vehibot.application.ports.conversation import ToolSpec
from vehibot.application.tools.base import (
    ToolArgumentError,
    ToolDefinition,
    choice,
    day,
    integer,
    optional_choice,
    optional_day,
    optional_integer,
    optional_text,
    text,
)
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.interval import MaintenanceInterval
from vehibot.domain.value_objects.measures import Kilometers, Money
from vehibot.domain.value_objects.sensitive import Plate, PolicyNumber, RegistrationNumber, Vin

MAINTENANCE_KINDS: dict[str, MaintenanceKind] = {
    "cambio_aceite": MaintenanceKind.OIL_CHANGE,
    "servicio_mayor": MaintenanceKind.MAJOR_SERVICE,
    "rotacion_llantas": MaintenanceKind.TIRE_ROTATION,
    "cambio_llantas": MaintenanceKind.TIRE_REPLACEMENT,
    "bateria": MaintenanceKind.BATTERY,
}
HISTORY_LIMIT_MAX = 20

# --- commands ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RegisterOwner:
    display_name: str


@dataclass(frozen=True, slots=True)
class ListVehicles:
    pass


@dataclass(frozen=True, slots=True)
class RegisterVehicle:
    alias: str
    make: str
    model: str
    year: int
    odometer: Kilometers | None = None
    plate: Plate | None = None
    vin: Vin | None = None


@dataclass(frozen=True, slots=True)
class GetVehicle:
    alias: str
    # Only these fields (plus the alias); None means all of them.
    fields: frozenset[str] | None = None


@dataclass(frozen=True, slots=True)
class UpdateOdometer:
    alias: str
    odometer: Kilometers


@dataclass(frozen=True, slots=True)
class SavePolicy:
    alias: str
    insurer: str
    number: PolicyNumber
    starts_on: date | None
    expires_on: date


@dataclass(frozen=True, slots=True)
class SaveRegistration:
    alias: str
    number: RegistrationNumber
    issued_on: date | None = None
    expires_on: date | None = None


@dataclass(frozen=True, slots=True)
class GetDocuments:
    alias: str


@dataclass(frozen=True, slots=True)
class LogService:
    alias: str
    occurred_on: date
    description: str
    kind: MaintenanceKind | None = None
    odometer: Kilometers | None = None
    cost: Money | None = None


@dataclass(frozen=True, slots=True)
class GetHistory:
    alias: str
    limit: int = 5


@dataclass(frozen=True, slots=True)
class GetPending:
    alias: str | None = None


@dataclass(frozen=True, slots=True)
class SetPlan:
    alias: str
    kind: MaintenanceKind
    interval: MaintenanceInterval


# --- schema helpers ------------------------------------------------------------------------

_ALIAS = {"type": "string", "description": "Alias del vehículo, como lo llama el usuario"}
_DATE = "Fecha AAAA-MM-DD"


def _schema(props: Mapping[str, object], required: tuple[str, ...] = ()) -> dict[str, object]:
    return {"type": "object", "properties": dict(props), "required": list(required)}


def _spec(name: str, description: str, schema: dict[str, object]) -> ToolSpec:
    return ToolSpec(name=name, description=description, input_schema=schema)


def _km(value: int | None) -> Kilometers | None:
    return None if value is None else Kilometers(value)


def _cost(args: Mapping[str, object]) -> Money | None:
    raw = args.get("costo")
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        raise ToolArgumentError("'costo' debe ser un número")
    try:
        return Money.of(str(raw).replace(",", "").replace("$", "").strip())
    except (InvalidOperation, ValueError) as exc:  # DomainError is a ValueError
        raise ToolArgumentError("'costo' debe ser un número") from exc


def _plate(args: Mapping[str, object]) -> Plate | None:
    raw = optional_text(args, "placa", max_len=20)
    return None if raw is None else Plate(raw)


def _vin(args: Mapping[str, object]) -> Vin | None:
    raw = optional_text(args, "vin", max_len=30)
    return None if raw is None else Vin(raw)


VEHICLE_FIELDS = ("marca", "modelo", "anio", "kilometraje", "placa", "vin")


def _vehicle_fields(args: Mapping[str, object]) -> frozenset[str] | None:
    raw = args.get("campos")
    if raw is None or raw == "" or raw == []:
        return None
    # A comma-separated string ("placa, vin"); a list is accepted too.
    items = raw.split(",") if isinstance(raw, str) else raw
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise ToolArgumentError("'campos' debe ser una lista de textos")
    fields = frozenset(i.strip().lower() for i in items if i.strip())
    unknown = fields - set(VEHICLE_FIELDS)
    if unknown:
        raise ToolArgumentError(f"'campos' solo acepta: {', '.join(VEHICLE_FIELDS)}")
    return fields or None


def _interval(args: Mapping[str, object]) -> MaintenanceInterval:
    km = optional_integer(args, "cada_km")
    months = optional_integer(args, "cada_meses")
    return MaintenanceInterval(km=_km(km), months=months)


# --- the catalog ---------------------------------------------------------------------------

TOOLS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        _spec(
            "registrar_usuario",
            "Registra al usuario la primera vez que usa VehiBot. Pide su nombre antes.",
            _schema(
                {"nombre": {"type": "string", "description": "Nombre del usuario"}}, ("nombre",)
            ),
        ),
        lambda a: RegisterOwner(text(a, "nombre", max_len=60)),
        requires_owner=False,
    ),
    ToolDefinition(
        _spec("listar_vehiculos", "Lista los vehículos del usuario con su alias.", _schema({})),
        lambda a: ListVehicles(),
    ),
    ToolDefinition(
        _spec(
            "registrar_vehiculo",
            "Registra un vehículo nuevo. Pide alias, marca, modelo y año si faltan; "
            "kilometraje, placa y VIN son opcionales.",
            _schema(
                {
                    "alias": {"type": "string", "description": "Nombre corto, ej. Vocho"},
                    "marca": {"type": "string"},
                    "modelo": {"type": "string"},
                    "anio": {"type": "integer", "description": "Año del modelo"},
                    "km": {"type": "integer", "description": "Kilometraje actual"},
                    "placa": {"type": "string"},
                    "vin": {"type": "string", "description": "Número de serie (17 caracteres)"},
                },
                ("alias", "marca", "modelo", "anio"),
            ),
        ),
        lambda a: RegisterVehicle(
            alias=text(a, "alias", max_len=30),
            make=text(a, "marca", max_len=40),
            model=text(a, "modelo", max_len=40),
            year=integer(a, "anio"),
            odometer=_km(optional_integer(a, "km")),
            plate=_plate(a),
            vin=_vin(a),
        ),
        sensitive_args=("placa", "vin"),
    ),
    ToolDefinition(
        _spec(
            "consultar_vehiculo",
            "Datos de un vehículo: marca, modelo, año, kilometraje, placa y VIN. Pide en "
            "'campos' solo lo que el usuario preguntó.",
            _schema(
                {
                    "alias": _ALIAS,
                    "campos": {
                        "type": "string",
                        "description": "Solo los datos que pidió el usuario, separados por coma: "
                        f'{", ".join(VEHICLE_FIELDS)}. Ej. "placa". Omítelo si pide todos.',
                    },
                },
                ("alias",),
            ),
        ),
        lambda a: GetVehicle(text(a, "alias", max_len=30), _vehicle_fields(a)),
    ),
    ToolDefinition(
        _spec(
            "actualizar_kilometraje",
            "Guarda el kilometraje actual de un vehículo. Avisa si un mantenimiento está cerca.",
            _schema({"alias": _ALIAS, "km": {"type": "integer"}}, ("alias", "km")),
        ),
        lambda a: UpdateOdometer(text(a, "alias", max_len=30), Kilometers(integer(a, "km"))),
    ),
    ToolDefinition(
        _spec(
            "guardar_poliza",
            "Guarda o reemplaza la póliza de seguro de un vehículo. Necesita aseguradora, "
            "número y fecha de vencimiento; pide las que falten. El inicio es opcional: "
            "no lo inventes.",
            _schema(
                {
                    "alias": _ALIAS,
                    "aseguradora": {"type": "string"},
                    "numero": {"type": "string", "description": "Número de póliza"},
                    "inicio": {"type": "string", "description": _DATE},
                    "fin": {"type": "string", "description": f"Vencimiento. {_DATE}"},
                },
                ("alias", "aseguradora", "numero", "fin"),
            ),
        ),
        lambda a: SavePolicy(
            alias=text(a, "alias", max_len=30),
            insurer=text(a, "aseguradora", max_len=60),
            number=PolicyNumber(text(a, "numero", max_len=40)),
            starts_on=optional_day(a, "inicio"),
            expires_on=day(a, "fin"),
        ),
        sensitive_args=("numero",),
    ),
    ToolDefinition(
        _spec(
            "guardar_tarjeta_circulacion",
            "Guarda o reemplaza la tarjeta de circulación de un vehículo. "
            "Algunos estados la expiden sin vencimiento.",
            _schema(
                {
                    "alias": _ALIAS,
                    "numero": {"type": "string", "description": "Folio de la tarjeta"},
                    "expedicion": {"type": "string", "description": _DATE},
                    "vencimiento": {"type": "string", "description": _DATE},
                },
                ("alias", "numero"),
            ),
        ),
        lambda a: SaveRegistration(
            alias=text(a, "alias", max_len=30),
            number=RegistrationNumber(text(a, "numero", max_len=40)),
            issued_on=optional_day(a, "expedicion"),
            expires_on=optional_day(a, "vencimiento"),
        ),
        sensitive_args=("numero",),
    ),
    ToolDefinition(
        _spec(
            "consultar_documentos",
            "Póliza de seguro y tarjeta de circulación de un vehículo, con sus vencimientos.",
            _schema({"alias": _ALIAS}, ("alias",)),
        ),
        lambda a: GetDocuments(text(a, "alias", max_len=30)),
    ),
    ToolDefinition(
        _spec(
            "registrar_servicio",
            "Registra algo que se le hizo a un vehículo (servicio, reparación, compra). "
            "Si es un mantenimiento conocido, indica 'tipo' para reiniciar su plan.",
            _schema(
                {
                    "alias": _ALIAS,
                    "fecha": {"type": "string", "description": _DATE},
                    "descripcion": {"type": "string"},
                    "tipo": {"type": "string", "enum": list(MAINTENANCE_KINDS)},
                    "km": {"type": "integer", "description": "Kilometraje en el servicio"},
                    "costo": {"type": "number", "description": "Pesos mexicanos"},
                },
                ("alias", "fecha", "descripcion"),
            ),
        ),
        lambda a: LogService(
            alias=text(a, "alias", max_len=30),
            occurred_on=day(a, "fecha"),
            description=text(a, "descripcion", max_len=200),
            kind=optional_choice(a, "tipo", MAINTENANCE_KINDS),
            odometer=_km(optional_integer(a, "km")),
            cost=_cost(a),
        ),
    ),
    ToolDefinition(
        _spec(
            "consultar_historial",
            "Últimos servicios registrados de un vehículo, del más reciente al más antiguo.",
            _schema(
                {
                    "alias": _ALIAS,
                    "limite": {"type": "integer", "description": f"1 a {HISTORY_LIMIT_MAX}"},
                },
                ("alias",),
            ),
        ),
        lambda a: GetHistory(
            text(a, "alias", max_len=30),
            max(1, min(HISTORY_LIMIT_MAX, optional_integer(a, "limite") or 5)),
        ),
    ),
    ToolDefinition(
        _spec(
            "consultar_pendientes",
            "Mantenimientos, póliza y tarjeta de circulación vencidos o por vencer. No sabe "
            "nada de verificación, tenencia ni multas. Sin alias, de todos los vehículos.",
            _schema({"alias": _ALIAS}),
        ),
        lambda a: GetPending(optional_text(a, "alias", max_len=30)),
    ),
    ToolDefinition(
        _spec(
            "configurar_mantenimiento",
            "Cambia cada cuánto toca un mantenimiento de un vehículo (km, meses o ambos; "
            "lo que ocurra primero).",
            _schema(
                {
                    "alias": _ALIAS,
                    "tipo": {"type": "string", "enum": list(MAINTENANCE_KINDS)},
                    "cada_km": {"type": "integer"},
                    "cada_meses": {"type": "integer"},
                },
                ("alias", "tipo"),
            ),
        ),
        lambda a: SetPlan(
            text(a, "alias", max_len=30), choice(a, "tipo", MAINTENANCE_KINDS), _interval(a)
        ),
    ),
)
