"""Mexican Spanish formatting for what the model and the user read. Pure functions."""

from datetime import date

from vehibot.domain.value_objects.enums import MaintenanceKind

_MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
)  # fmt: skip
_WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def format_date(value: date) -> str:
    """`20 de diciembre de 2026`."""
    return f"{value.day} de {_MONTHS[value.month - 1]} de {value.year}"


def format_long_date(value: date) -> str:
    """`sábado 12 de diciembre de 2026`."""
    return f"{_WEEKDAYS[value.weekday()]} {format_date(value)}"


def format_km(value: int) -> str:
    """`85,300 km` (Mexico uses a comma for thousands)."""
    return f"{value:,} km"


KIND_LABELS: dict[MaintenanceKind, str] = {
    MaintenanceKind.OIL_CHANGE: "cambio de aceite",
    MaintenanceKind.MAJOR_SERVICE: "servicio mayor",
    MaintenanceKind.TIRE_ROTATION: "rotación de llantas",
    MaintenanceKind.TIRE_REPLACEMENT: "cambio de llantas",
    MaintenanceKind.BATTERY: "batería",
}
