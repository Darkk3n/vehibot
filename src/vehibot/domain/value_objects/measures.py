from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from vehibot.domain.errors import DomainError

MAX_ODOMETER_KM = 2_000_000
_CENTS = Decimal("0.01")


@dataclass(frozen=True, slots=True, order=True)
class Kilometers:
    value: int

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isinstance(self.value, int):
            raise DomainError("Kilometers must be an integer")
        if not 0 <= self.value <= MAX_ODOMETER_KM:
            raise DomainError(f"Kilometers must be between 0 and {MAX_ODOMETER_KM}")

    def __add__(self, other: "Kilometers") -> "Kilometers":
        return Kilometers(self.value + other.value)

    def __str__(self) -> str:
        return f"{self.value:,} km"


@dataclass(frozen=True, slots=True)
class Money:
    """An amount in Mexican pesos, rounded half-up to cents. Never negative."""

    amount: Decimal
    currency: str = "MXN"

    def __post_init__(self) -> None:
        if self.currency != "MXN":
            raise DomainError("Only MXN is supported")
        if isinstance(self.amount, float):
            raise DomainError("Money amount must be a Decimal or text, not a float")
        try:
            amount = Decimal(self.amount)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise DomainError("Money amount must be a number") from exc
        if not amount.is_finite() or amount < 0:
            raise DomainError("Money amount must be zero or positive")
        object.__setattr__(self, "amount", amount.quantize(_CENTS, rounding=ROUND_HALF_UP))

    @classmethod
    def of(cls, amount: str | int) -> "Money":
        return cls(Decimal(amount))
