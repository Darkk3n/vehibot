from vehibot.domain.errors import DomainError
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField


def clean_text(value: str, label: str, *, max_len: int, min_len: int = 1) -> str:
    """Trim and collapse whitespace, then check the length."""
    if not isinstance(value, str):
        raise DomainError(f"{label} must be text")
    cleaned = " ".join(value.split())
    if not min_len <= len(cleaned) <= max_len:
        raise DomainError(f"{label} must have {min_len} to {max_len} characters")
    return cleaned


def check_sealed(value: SealedValue | None, expected: SensitiveField) -> None:
    if value is not None and value.kind is not expected:
        raise DomainError(f"Expected a sealed {expected}, got {value.kind}")


def check_version(version: int) -> None:
    if version < 0:
        raise DomainError("Version cannot be negative")
