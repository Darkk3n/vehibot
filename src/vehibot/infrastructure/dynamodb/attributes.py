"""Convert between plain Python values and DynamoDB's low-level attribute format.

Supported: str, int, Decimal, bool, bytes, None (attribute omitted), dict and list.
Numbers come back as int when they have no fraction, otherwise as Decimal (never float).
"""

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

AttributeValue = dict[str, Any]
Item = dict[str, Any]


def to_attribute(value: object) -> AttributeValue:
    if isinstance(value, bool):  # before int: bool is an int subclass
        return {"BOOL": value}
    if isinstance(value, str):
        return {"S": value}
    if isinstance(value, int | Decimal):
        return {"N": str(value)}
    if isinstance(value, bytes):
        return {"B": value}
    if isinstance(value, Mapping):
        return {"M": to_item(value)}
    if isinstance(value, list | tuple):
        return {"L": [to_attribute(v) for v in value]}
    raise TypeError(f"Unsupported attribute type: {type(value).__name__}")


def from_attribute(attr: Mapping[str, Any]) -> object:
    (kind, raw), *_ = attr.items()
    if kind == "S":
        return str(raw)
    if kind == "N":
        number = Decimal(raw)
        return int(number) if number == number.to_integral_value() and "." not in raw else number
    if kind == "B":
        return bytes(raw)
    if kind == "BOOL":
        return bool(raw)
    if kind == "NULL":
        return None
    if kind == "M":
        return from_item(raw)
    if kind == "L":
        return [from_attribute(v) for v in raw]
    raise TypeError(f"Unsupported attribute kind: {kind}")


def to_item(values: Mapping[str, object]) -> Item:
    """None values are dropped: an absent attribute means 'no value' (keeps GSI1 sparse)."""
    return {k: to_attribute(v) for k, v in values.items() if v is not None}


def from_item(item: Mapping[str, Any]) -> dict[str, Any]:
    return {k: from_attribute(v) for k, v in item.items()}
