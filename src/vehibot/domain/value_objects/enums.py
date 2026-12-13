from enum import StrEnum


class Source(StrEnum):
    """Where a write came from. Stored as `source` on every item."""

    TELEGRAM = "telegram"
    WEB = "web"
    SCHEDULER = "scheduler"


class MaintenanceKind(StrEnum):
    OIL_CHANGE = "oil_change"
    MAJOR_SERVICE = "major_service"
    TIRE_ROTATION = "tire_rotation"
    TIRE_REPLACEMENT = "tire_replacement"
    BATTERY = "battery"


class DocumentKind(StrEnum):
    INSURANCE_POLICY = "insurance_policy"
    REGISTRATION_CARD = "registration_card"
