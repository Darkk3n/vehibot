"""Field-level envelope encryption: KMS data keys + AES-256-GCM (FieldCipher port).

Each sensitive value is encrypted locally with a 256-bit data key. The data key comes from
`GenerateDataKey` on the field key, bound to the encryption context
`{app: vehibot, field: <field>, owner: <userId>}`. The same context (as bytes) is the GCM
associated data, so a ciphertext can't be moved to another owner or field even while its data
key is cached.

Stored blob (bytes, DynamoDB binary):

    version (1) | len(encrypted data key) (2, big-endian) | encrypted data key | nonce (12) |
    ciphertext + GCM tag (16)

Data keys are cached per Lambda container (both directions) for a few minutes and a bounded
number of uses, so a conversation costs at most one KMS call per field and owner.
Every reveal records an audit entry *before* calling KMS, so no decrypt goes unaudited.
"""

import os
import struct
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import ClientError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from vehibot.application.errors import ApplicationError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.security import AuditEntry, AuditLog
from vehibot.application.ports.system import AppLogger
from vehibot.domain.value_objects.ids import UserId
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField

FORMAT_VERSION = 1
NONCE_BYTES = 12
TAG_BYTES = 16
APP_CONTEXT = {"app": "vehibot"}  # the permissions boundary denies any other KMS context
REVEAL_ACTION = "reveal"
REVEAL_FAILED_ACTION = "reveal_failed"
# Tool errors reach the model as-is, so they are user-facing (Spanish) and carry no value.
SEAL_FAILED = "No pude proteger ese dato en este momento; intenta de nuevo en unos minutos."
REVEAL_FAILED = "No pude leer ese dato protegido."

_HEADER = struct.Struct(">BH")


class FieldCipherError(ApplicationError):
    """A stored value can't be decrypted (corrupt, wrong owner or wrong field)."""


@dataclass(slots=True)
class _CachedKey:
    plaintext: bytes
    encrypted: bytes
    expires_at: float
    uses: int = 0


class _KeyCache:
    """Small LRU of data keys with a time limit and a use limit per entry."""

    def __init__(self, ttl_seconds: float, max_uses: int, max_entries: int) -> None:
        self._ttl = ttl_seconds
        self._max_uses = max_uses
        self._max_entries = max_entries
        self._entries: OrderedDict[object, _CachedKey] = OrderedDict()

    def get(self, key: object, now: float) -> _CachedKey | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        if entry.expires_at <= now or entry.uses >= self._max_uses:
            del self._entries[key]
            return None
        entry.uses += 1
        self._entries.move_to_end(key)
        return entry

    def put(self, key: object, plaintext: bytes, encrypted: bytes, now: float) -> _CachedKey:
        """Store a fresh key, counted as used once (by the caller that fetched it)."""
        entry = _CachedKey(plaintext, encrypted, now + self._ttl, uses=1)
        self._entries[key] = entry
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)
        return entry


def encryption_context(field: SensitiveField, owner_id: UserId) -> dict[str, str]:
    return {**APP_CONTEXT, "field": field.value, "owner": str(owner_id)}


def _aad(context: dict[str, str]) -> bytes:
    return "|".join(f"{k}={context[k]}" for k in sorted(context)).encode()


class KmsFieldCipher:
    def __init__(
        self,
        kms_client: Any,
        key_id: str,
        audit: AuditLog,
        logger: AppLogger,
        *,
        ttl_seconds: float = 300.0,
        max_uses: int = 1000,
        max_entries: int = 128,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """`kms_client` is a boto3 `kms` client; `key_id` is the field key's ARN."""
        self._kms = kms_client
        self._key_id = key_id
        self._audit = audit
        self._logger = logger
        self._now = monotonic
        self._encrypt_keys = _KeyCache(ttl_seconds, max_uses, max_entries)
        self._decrypt_keys = _KeyCache(ttl_seconds, max_uses, max_entries)

    def seal(self, plaintext: str, field: SensitiveField, owner_id: UserId) -> SealedValue:
        started = time.monotonic()
        context = encryption_context(field, owner_id)
        cache_key = (field, str(owner_id))
        now = self._now()
        data_key = self._encrypt_keys.get(cache_key, now)
        cached = data_key is not None
        if data_key is None:
            try:
                response = self._kms.generate_data_key(
                    KeyId=self._key_id, KeySpec="AES_256", EncryptionContext=context
                )
            except ClientError as exc:
                self._log_failure("field_seal", field, owner_id, exc)
                raise FieldCipherError(SEAL_FAILED) from None
            data_key = self._encrypt_keys.put(
                cache_key, response["Plaintext"], response["CiphertextBlob"], now
            )
        nonce = os.urandom(NONCE_BYTES)
        body = AESGCM(data_key.plaintext).encrypt(nonce, plaintext.encode(), _aad(context))
        blob = _HEADER.pack(FORMAT_VERSION, len(data_key.encrypted)) + data_key.encrypted
        self._logger.debug(
            "field sealed",
            action="field_seal",
            userId=str(owner_id),
            field=field.value,
            cachedKey=cached,
            durationMs=round((time.monotonic() - started) * 1000),
        )
        return SealedValue(field, blob + nonce + body)

    def reveal(
        self, sealed: SealedValue, owner_id: UserId, ctx: RequestContext, purpose: str
    ) -> str:
        started = time.monotonic()
        encrypted_key, nonce, body = _split(sealed.ciphertext)
        details = {"field": sealed.kind.value, "purpose": purpose}
        # Audit first: a decrypt must never happen without its record.
        self._audit.record(AuditEntry(REVEAL_ACTION, owner_id, ctx, details))
        try:
            value, cached = self._decrypt(encrypted_key, nonce, body, sealed.kind, owner_id)
        except (FieldCipherError, ClientError) as exc:
            self._log_failure("field_reveal", sealed.kind, owner_id, exc, ctx)
            self._audit.record(
                AuditEntry(
                    REVEAL_FAILED_ACTION,
                    owner_id,
                    ctx,
                    {**details, "errorType": type(exc).__name__},
                )
            )
            raise FieldCipherError(REVEAL_FAILED) from None
        self._logger.debug(
            "field revealed",
            action="field_reveal",
            userId=str(owner_id),
            source=ctx.source.value,
            requestId=ctx.request_id,
            updateId=ctx.update_id,
            field=sealed.kind.value,
            cachedKey=cached,
            durationMs=round((time.monotonic() - started) * 1000),
        )
        return value

    def _decrypt(
        self,
        encrypted_key: bytes,
        nonce: bytes,
        body: bytes,
        field: SensitiveField,
        owner_id: UserId,
    ) -> tuple[str, bool]:
        context = encryption_context(field, owner_id)
        cache_key = (encrypted_key, field, str(owner_id))
        now = self._now()
        data_key = self._decrypt_keys.get(cache_key, now)
        cached = data_key is not None
        if data_key is None:
            try:
                response = self._kms.decrypt(
                    KeyId=self._key_id, CiphertextBlob=encrypted_key, EncryptionContext=context
                )
            except self._kms.exceptions.InvalidCiphertextException:
                raise FieldCipherError(REVEAL_FAILED) from None
            data_key = self._decrypt_keys.put(cache_key, response["Plaintext"], encrypted_key, now)
        try:
            plain = AESGCM(data_key.plaintext).decrypt(nonce, body, _aad(context))
        except InvalidTag:
            raise FieldCipherError(REVEAL_FAILED) from None
        return plain.decode(), cached

    def _log_failure(
        self,
        action: str,
        field: SensitiveField,
        owner_id: UserId,
        exc: Exception,
        ctx: RequestContext | None = None,
    ) -> None:
        # The exception type only: KMS messages can echo the encryption context.
        self._logger.warning(
            "field cipher failed",
            action=action,
            userId=str(owner_id),
            source=ctx.source.value if ctx else None,
            requestId=ctx.request_id if ctx else None,
            updateId=ctx.update_id if ctx else None,
            field=field.value,
            errorType=type(exc).__name__,
        )


def _split(blob: bytes) -> tuple[bytes, bytes, bytes]:
    if len(blob) < _HEADER.size:
        raise FieldCipherError("The stored value is malformed")
    version, key_length = _HEADER.unpack_from(blob)
    start = _HEADER.size
    key_end = start + key_length
    if (
        version != FORMAT_VERSION
        or key_length == 0
        or len(blob) < key_end + NONCE_BYTES + TAG_BYTES
    ):
        raise FieldCipherError("The stored value is malformed")
    return blob[start:key_end], blob[key_end : key_end + NONCE_BYTES], blob[key_end + NONCE_BYTES :]
