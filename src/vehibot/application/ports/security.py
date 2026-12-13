from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from vehibot.application.ports.context import RequestContext
from vehibot.domain.value_objects.ids import UserId
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField


class FieldCipher(Protocol):
    """Field-level envelope encryption (KMS + AES-GCM, cached data keys). Implemented in
    infrastructure/kms (Stage 3). The encryption context always includes `app=vehibot`,
    the field and the owner, so a ciphertext can't be replayed onto another owner or field.
    """

    def seal(self, plaintext: str, field: SensitiveField, owner_id: UserId) -> SealedValue: ...

    def reveal(
        self, sealed: SealedValue, owner_id: UserId, ctx: RequestContext, purpose: str
    ) -> str:
        """Decrypt for sending to the owner. Always writes an audit entry before returning.
        Never call this to build a prompt."""
        ...


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """Written as `AUDIT#...` under the owner's partition, TTL 90 days. No sensitive values."""

    action: str
    owner_id: UserId
    ctx: RequestContext
    details: Mapping[str, str] = field(default_factory=dict)


class AuditLog(Protocol):
    def record(self, entry: AuditEntry) -> None: ...
