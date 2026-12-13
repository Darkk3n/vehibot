from decimal import Decimal

import pytest

from vehibot.domain.errors import DomainError
from vehibot.domain.value_objects.ids import UserId, VehicleId
from vehibot.domain.value_objects.interval import MaintenanceInterval
from vehibot.domain.value_objects.measures import Kilometers, Money
from vehibot.domain.value_objects.sensitive import (
    REDACTED,
    Plate,
    PolicyNumber,
    RegistrationNumber,
    SealedValue,
    SensitiveField,
    Vin,
)

ULID = "01JF0000000000000000000000"
VIN = "3VWFE21C04M000001"


class TestIds:
    def test_accepts_ulid(self) -> None:
        assert str(UserId(ULID)) == ULID

    @pytest.mark.parametrize(
        "bad", ["", "123", ULID.lower(), "81JF0000000000000000000000", "01JF000000000000000000000I"]
    )
    def test_rejects_non_ulid(self, bad: str) -> None:
        with pytest.raises(DomainError):
            VehicleId(bad)

    def test_ids_of_different_kinds_are_not_equal(self) -> None:
        assert UserId(ULID) != VehicleId(ULID)


class TestSensitive:
    def test_plate_is_normalized(self) -> None:
        assert Plate(" abc-12 3 ").reveal() == "ABC123"

    @pytest.mark.parametrize("bad", ["AB1", "ABCDEFGHI", "ABC*12"])
    def test_plate_rejects_bad_values(self, bad: str) -> None:
        with pytest.raises(DomainError):
            Plate(bad)

    def test_vin_keeps_last4_in_clear(self) -> None:
        assert Vin(VIN.lower()).last4 == "0001"

    @pytest.mark.parametrize("bad", [VIN[:-1], VIN[:-1] + "O", VIN[:-1] + "I", VIN[:-1] + "Q"])
    def test_vin_rejects_bad_values(self, bad: str) -> None:
        with pytest.raises(DomainError):
            Vin(bad)

    def test_policy_and_registration_numbers(self) -> None:
        assert PolicyNumber(" pol-123/45 ").reveal() == "POL-123/45"
        assert RegistrationNumber("ab 12-34").reveal() == "AB1234"
        with pytest.raises(DomainError):
            PolicyNumber("x")

    @pytest.mark.parametrize(
        "value",
        [Plate("ABC123"), Vin(VIN), PolicyNumber("POL-1"), RegistrationNumber("AB1234")],
    )
    def test_never_shows_the_value(self, value: object) -> None:
        secret = value.reveal()  # type: ignore[attr-defined]
        assert secret not in repr(value)
        assert secret not in str(value)
        assert secret not in f"{value!r} {value}"
        assert str(value) == REDACTED

    def test_error_messages_do_not_echo_the_input(self) -> None:
        with pytest.raises(DomainError) as exc:
            Plate("SECRET*1")
        assert "SECRET" not in str(exc.value)

    def test_sealed_value_hides_ciphertext(self) -> None:
        sealed = SealedValue(SensitiveField.PLATE, b"\x01ciphertext")
        assert "ciphertext" not in repr(sealed)
        with pytest.raises(DomainError):
            SealedValue(SensitiveField.PLATE, b"")


class TestMeasures:
    def test_kilometers_bounds(self) -> None:
        assert Kilometers(0) < Kilometers(1)
        assert Kilometers(5) + Kilometers(10) == Kilometers(15)
        for bad in (-1, 2_000_001):
            with pytest.raises(DomainError):
                Kilometers(bad)

    def test_kilometers_rejects_bool_and_float(self) -> None:
        with pytest.raises(DomainError):
            Kilometers(True)
        with pytest.raises(DomainError):
            Kilometers(1.5)  # type: ignore[arg-type]

    def test_money_rounds_to_cents(self) -> None:
        assert Money.of("1250.505").amount == Decimal("1250.51")
        assert Money.of(100).amount == Decimal("100.00")

    @pytest.mark.parametrize("bad", ["-1", "NaN", "Infinity"])
    def test_money_rejects_negative_and_non_finite(self, bad: str) -> None:
        with pytest.raises(DomainError):
            Money(Decimal(bad))

    def test_money_rejects_floats(self) -> None:
        with pytest.raises(DomainError):
            Money(1250.505)  # type: ignore[arg-type]

    def test_money_is_mxn_only(self) -> None:
        with pytest.raises(DomainError):
            Money(Decimal(1), currency="USD")


class TestInterval:
    def test_needs_km_or_months(self) -> None:
        with pytest.raises(DomainError):
            MaintenanceInterval()

    def test_rejects_zero_km_and_bad_months(self) -> None:
        with pytest.raises(DomainError):
            MaintenanceInterval(km=Kilometers(0))
        with pytest.raises(DomainError):
            MaintenanceInterval(months=0)
