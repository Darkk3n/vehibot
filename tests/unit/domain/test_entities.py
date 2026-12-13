from datetime import date

import pytest

from vehibot.domain.entities.documents import InsurancePolicy, RegistrationCard
from vehibot.domain.entities.event import ServiceEvent
from vehibot.domain.entities.owner import Owner
from vehibot.domain.entities.vehicle import Vehicle, alias_key
from vehibot.domain.errors import DomainError
from vehibot.domain.value_objects.ids import EventId, UserId, VehicleId
from vehibot.domain.value_objects.measures import Kilometers
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField

OWNER = UserId("01JF0000000000000000000001")
VEH = VehicleId("01JF0000000000000000000002")


def sealed(kind: SensitiveField) -> SealedValue:
    return SealedValue(kind, b"ct")


def vehicle(**overrides: object) -> Vehicle:
    fields: dict[str, object] = {
        "vehicle_id": VEH,
        "owner_id": OWNER,
        "alias": "  El   Rojo ",
        "make": "Nissan",
        "model": "Versa",
        "year": 2020,
        "odometer": Kilometers(45_000),
    }
    fields.update(overrides)
    return Vehicle(**fields)  # type: ignore[arg-type]


def test_owner_name_is_cleaned_and_required() -> None:
    assert Owner(OWNER, "  Ana  María ").display_name == "Ana María"
    with pytest.raises(DomainError):
        Owner(OWNER, "   ")


def test_owner_timezone_must_be_mexican() -> None:
    assert Owner(OWNER, "Ana", timezone="America/Tijuana").timezone == "America/Tijuana"
    with pytest.raises(DomainError):
        Owner(OWNER, "Ana", timezone="CDMX")


class TestVehicle:
    def test_text_fields_are_cleaned(self) -> None:
        assert vehicle().alias == "El Rojo"

    def test_alias_key_ignores_case_and_accents(self) -> None:
        assert alias_key("La  Camioneta") == alias_key("la camioneta")
        assert vehicle(alias="Jeep Azúl").alias_key == "jeep azul"

    def test_year_bounds(self) -> None:
        with pytest.raises(DomainError):
            vehicle(year=1900)

    def test_sealed_fields_must_match_their_kind(self) -> None:
        vehicle(plate=sealed(SensitiveField.PLATE))
        with pytest.raises(DomainError):
            vehicle(plate=sealed(SensitiveField.VIN))

    def test_vin_requires_last4(self) -> None:
        vehicle(vin=sealed(SensitiveField.VIN), vin_last4="0001")
        with pytest.raises(DomainError):
            vehicle(vin=sealed(SensitiveField.VIN))
        with pytest.raises(DomainError):
            vehicle(vin_last4="0001")
        with pytest.raises(DomainError):
            vehicle(vin=sealed(SensitiveField.VIN), vin_last4="ab-1")

    def test_odometer_moves_forward_only(self) -> None:
        updated = vehicle().with_odometer(Kilometers(46_000), date(2026, 12, 1))
        assert updated.odometer == Kilometers(46_000)
        assert updated.odometer_updated_on == date(2026, 12, 1)
        with pytest.raises(DomainError):
            vehicle().with_odometer(Kilometers(44_999), date(2026, 12, 1))


class TestDocuments:
    def test_policy_must_expire_after_start(self) -> None:
        policy = InsurancePolicy(
            OWNER, VEH, "Qualitas", sealed(SensitiveField.POLICY_NUMBER),
            date(2026, 1, 1), date(2027, 1, 1),
        )  # fmt: skip
        assert policy.due_on == date(2027, 1, 1)
        with pytest.raises(DomainError):
            InsurancePolicy(
                OWNER, VEH, "Qualitas", sealed(SensitiveField.POLICY_NUMBER),
                date(2026, 1, 1), date(2026, 1, 1),
            )  # fmt: skip

    def test_policy_number_kind(self) -> None:
        with pytest.raises(DomainError):
            InsurancePolicy(
                OWNER, VEH, "GNP", sealed(SensitiveField.PLATE), date(2026, 1, 1), date(2027, 1, 1)
            )

    def test_registration_without_expiry_has_no_due_date(self) -> None:
        card = RegistrationCard(OWNER, VEH, sealed(SensitiveField.REGISTRATION_NUMBER))
        assert card.due_on is None


def test_event_description_is_required() -> None:
    event_id = EventId("01JF0000000000000000000003")
    with pytest.raises(DomainError):
        ServiceEvent(event_id, OWNER, VEH, date(2026, 12, 1), " ")
