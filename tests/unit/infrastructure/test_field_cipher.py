"""KMS envelope field cipher and the audit log.

A fake KMS counts calls and enforces the encryption context (cache behaviour, audit order);
moto's KMS and DynamoDB check the whole path: seal, store, reveal, audit item.
"""

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.security import AuditEntry
from vehibot.domain.value_objects.enums import Source
from vehibot.domain.value_objects.ids import UserId
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField
from vehibot.infrastructure.dynamodb import DynamoAuditLog, DynamoTable
from vehibot.infrastructure.dynamodb.attributes import from_item
from vehibot.infrastructure.kms.field_cipher import FieldCipherError, KmsFieldCipher
from vehibot.infrastructure.system import UlidGenerator

OWNER = UserId("01JF0000000000000000000001")
OTHER = UserId("01JF0000000000000000000009")
CTX = RequestContext(source=Source.TELEGRAM, request_id="req-1", actor=OWNER, update_id=7)
KEY_ARN = "arn:aws:kms:us-east-2:111122223333:key/test"
PLATE = "ABC1234"


class RecordingLogger:
    def __init__(self) -> None:
        self.records: list[tuple[str, str, dict[str, object]]] = []

    def _add(self, level: str, message: str, fields: dict[str, object]) -> None:
        self.records.append((level, message, fields))

    def debug(self, message: str, **fields: object) -> None:
        self._add("DEBUG", message, fields)

    def info(self, message: str, **fields: object) -> None:
        self._add("INFO", message, fields)

    def warning(self, message: str, **fields: object) -> None:
        self._add("WARNING", message, fields)

    def error(self, message: str, **fields: object) -> None:
        self._add("ERROR", message, fields)


LOG = RecordingLogger()


class _InvalidCiphertextError(Exception):
    pass


class FakeKms:
    """Data keys are random; the 'encrypted' key remembers its context like KMS does."""

    class exceptions:  # noqa: N801 - mirrors boto3's client.exceptions
        InvalidCiphertextException = _InvalidCiphertextError

    def __init__(self) -> None:
        self.generated: list[dict[str, str]] = []
        self.decrypted = 0
        self._keys: dict[bytes, tuple[bytes, dict[str, str]]] = {}

    def generate_data_key(self, **kw: Any) -> dict[str, bytes]:
        assert kw["KeyId"] == KEY_ARN
        assert kw["KeySpec"] == "AES_256"
        context = dict(kw["EncryptionContext"])
        self.generated.append(context)
        plaintext, blob = os.urandom(32), os.urandom(40)
        self._keys[blob] = (plaintext, context)
        return {"Plaintext": plaintext, "CiphertextBlob": blob}

    def decrypt(self, **kw: Any) -> dict[str, bytes]:
        assert kw["KeyId"] == KEY_ARN
        self.decrypted += 1
        plaintext, context = self._keys.get(kw["CiphertextBlob"], (b"", {}))
        if not plaintext or context != kw["EncryptionContext"]:
            raise _InvalidCiphertextError
        return {"Plaintext": plaintext}


class FakeAudit:
    def __init__(self, kms: FakeKms | None = None, fail: bool = False) -> None:
        self.entries: list[AuditEntry] = []
        self.kms_decrypts_seen: list[int] = []
        self._kms = kms
        self._fail = fail

    def record(self, entry: AuditEntry) -> None:
        if self._fail:
            raise RuntimeError("audit store down")
        self.kms_decrypts_seen.append(self._kms.decrypted if self._kms else -1)
        self.entries.append(entry)


class Ticker:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def kms() -> FakeKms:
    return FakeKms()


def _cipher(kms: Any, audit: Any, clock: Ticker | None = None, **kw: Any) -> KmsFieldCipher:
    return KmsFieldCipher(kms, KEY_ARN, audit, LOG, monotonic=clock or Ticker(), **kw)


# --------------------------------------------------------------------- fake KMS
def test_round_trip_and_no_clear_text(kms: FakeKms) -> None:
    audit = FakeAudit(kms)
    cipher = _cipher(kms, audit)
    sealed = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)

    assert sealed.kind is SensitiveField.PLATE
    assert PLATE.encode() not in sealed.ciphertext
    assert cipher.reveal(sealed, OWNER, CTX, "reply") == PLATE
    assert kms.generated == [{"app": "vehibot", "field": "plate", "owner": str(OWNER)}]


def test_reveal_audits_before_decrypting(kms: FakeKms) -> None:
    audit = FakeAudit(kms)
    cipher = _cipher(kms, audit)
    sealed = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    cipher.reveal(sealed, OWNER, CTX, "reply")

    (entry,) = audit.entries
    assert entry.action == "reveal"
    assert entry.owner_id == OWNER
    assert entry.ctx == CTX
    assert dict(entry.details) == {"field": "plate", "purpose": "reply"}
    assert audit.kms_decrypts_seen == [0]  # recorded before the KMS call
    assert PLATE not in repr(entry)


def test_no_decrypt_when_audit_fails(kms: FakeKms) -> None:
    sealed = _cipher(kms, FakeAudit()).seal(PLATE, SensitiveField.PLATE, OWNER)
    with pytest.raises(RuntimeError):
        _cipher(kms, FakeAudit(fail=True)).reveal(sealed, OWNER, CTX, "reply")
    assert kms.decrypted == 0


def test_same_value_twice_gives_different_ciphertexts_and_one_data_key(kms: FakeKms) -> None:
    cipher = _cipher(kms, FakeAudit())
    first = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    second = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)

    assert first.ciphertext != second.ciphertext
    assert len(kms.generated) == 1


def test_data_key_per_field_and_owner(kms: FakeKms) -> None:
    cipher = _cipher(kms, FakeAudit())
    cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    cipher.seal("1HGCM82633A004352", SensitiveField.VIN, OWNER)
    cipher.seal(PLATE, SensitiveField.PLATE, OTHER)
    assert len(kms.generated) == 3


def test_decrypted_data_key_is_cached(kms: FakeKms) -> None:
    cipher = _cipher(kms, FakeAudit())
    sealed = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    reader = _cipher(kms, FakeAudit())  # a fresh container: nothing cached yet
    reader.reveal(sealed, OWNER, CTX, "reply")
    reader.reveal(sealed, OWNER, CTX, "reply")
    assert kms.decrypted == 1


def test_data_key_expires(kms: FakeKms) -> None:
    clock = Ticker()
    cipher = _cipher(kms, FakeAudit(), clock, ttl_seconds=300)
    cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    clock.now += 299
    cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    clock.now += 1
    cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    assert len(kms.generated) == 2


def test_data_key_use_limit(kms: FakeKms) -> None:
    cipher = _cipher(kms, FakeAudit(), max_uses=2)
    for _ in range(5):
        cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    assert len(kms.generated) == 3


def test_other_owner_cannot_reveal_even_with_cached_key(kms: FakeKms) -> None:
    cipher = _cipher(kms, FakeAudit())
    sealed = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    cipher.reveal(sealed, OWNER, CTX, "reply")  # data key now cached
    with pytest.raises(FieldCipherError):
        cipher.reveal(sealed, OTHER, CTX, "reply")


def test_value_cannot_be_moved_to_another_field(kms: FakeKms) -> None:
    cipher = _cipher(kms, FakeAudit())
    sealed = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    cipher.reveal(sealed, OWNER, CTX, "reply")
    moved = SealedValue(SensitiveField.POLICY_NUMBER, sealed.ciphertext)
    with pytest.raises(FieldCipherError):
        cipher.reveal(moved, OWNER, CTX, "reply")


def test_tampered_ciphertext_is_rejected(kms: FakeKms) -> None:
    cipher = _cipher(kms, FakeAudit())
    sealed = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    tampered = sealed.ciphertext[:-1] + bytes([sealed.ciphertext[-1] ^ 1])
    with pytest.raises(FieldCipherError):
        cipher.reveal(SealedValue(SensitiveField.PLATE, tampered), OWNER, CTX, "reply")


@pytest.mark.parametrize(
    "blob", [b"\x01", b"\x02\x00\x04abcd" + bytes(40), b"\x01\x00\x00" + bytes(40)]
)
def test_malformed_blob_is_rejected(kms: FakeKms, blob: bytes) -> None:
    audit = FakeAudit()
    with pytest.raises(FieldCipherError):
        _cipher(kms, audit).reveal(SealedValue(SensitiveField.PLATE, blob), OWNER, CTX, "reply")
    assert audit.entries == []  # nothing to decrypt, nothing audited
    assert kms.decrypted == 0


# ---------------------------------------------------------- moto KMS + DynamoDB
class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 12, 13, 18, 0, tzinfo=UTC)

    def today(self, timezone: str = "America/Mexico_City") -> date:
        return date(2026, 12, 13)


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, Any, str]]:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        ddb = boto3.client("dynamodb", region_name="us-east-2")
        ddb.create_table(
            TableName="vehibot-test",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
        )
        kms = boto3.client("kms", region_name="us-east-2")
        key_arn = kms.create_key()["KeyMetadata"]["Arn"]
        yield ddb, kms, key_arn


def test_end_to_end_with_audit_item(aws: tuple[Any, Any, str]) -> None:
    ddb, kms, key_arn = aws
    clock = FixedClock()
    table = DynamoTable(ddb, "vehibot-test", clock)
    cipher = KmsFieldCipher(kms, key_arn, DynamoAuditLog(table, clock, UlidGenerator()), LOG)

    sealed = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    assert cipher.reveal(sealed, OWNER, CTX, "reply") == PLATE

    items = [from_item(i) for i in ddb.scan(TableName="vehibot-test")["Items"]]
    (audit,) = items
    assert audit["PK"] == f"USER#{OWNER}"
    assert audit["SK"].startswith("AUDIT#2026-12-13T18:00:00+00:00#")
    assert audit["entity"] == "audit"
    assert audit["action"] == "reveal"
    assert audit["userId"] == str(OWNER)
    assert audit["details"] == {"field": "plate", "purpose": "reply"}
    assert audit["source"] == "telegram"
    assert audit["requestId"] == "req-1"
    assert audit["createdBy"] == str(OWNER)
    assert audit["ttl"] == int(datetime(2027, 3, 13, 18, 0, tzinfo=UTC).timestamp())
    assert PLATE not in repr(items)


def test_kms_rejects_another_owner_without_cache(aws: tuple[Any, Any, str]) -> None:
    ddb, kms, key_arn = aws
    clock = FixedClock()
    audit = DynamoAuditLog(DynamoTable(ddb, "vehibot-test", clock), clock, UlidGenerator())
    sealed = KmsFieldCipher(kms, key_arn, audit, LOG).seal(PLATE, SensitiveField.PLATE, OWNER)
    with pytest.raises(FieldCipherError):
        KmsFieldCipher(kms, key_arn, audit, LOG).reveal(sealed, OTHER, CTX, "reply")


# ------------------------------------------------------------- failure handling
class ThrottledKms(FakeKms):
    def generate_data_key(self, **kw: Any) -> dict[str, bytes]:
        raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "x"}}, "Gen")


def test_kms_error_on_seal_becomes_a_tool_error_and_is_logged() -> None:
    log = RecordingLogger()
    cipher = KmsFieldCipher(ThrottledKms(), KEY_ARN, FakeAudit(), log)
    with pytest.raises(FieldCipherError):  # an ApplicationError: the registry reports it
        cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    ((level, _, fields),) = log.records
    assert level == "WARNING"
    assert fields["action"] == "field_seal"
    assert fields["errorType"] == "ClientError"
    assert PLATE not in repr(log.records)


def test_failed_reveal_is_audited_as_failed(kms: FakeKms) -> None:
    audit = FakeAudit(kms)
    cipher = _cipher(kms, audit)
    sealed = cipher.seal(PLATE, SensitiveField.PLATE, OWNER)
    with pytest.raises(FieldCipherError):
        cipher.reveal(sealed, OTHER, CTX, "reply")
    assert [e.action for e in audit.entries] == ["reveal", "reveal_failed"]
    assert audit.entries[1].details["errorType"] == "FieldCipherError"


def test_successful_reveal_logs_without_the_value(kms: FakeKms) -> None:
    log = RecordingLogger()
    cipher = KmsFieldCipher(kms, KEY_ARN, FakeAudit(), log)
    cipher.reveal(cipher.seal(PLATE, SensitiveField.PLATE, OWNER), OWNER, CTX, "reply")
    actions = [fields["action"] for _, _, fields in log.records]
    assert actions == ["field_seal", "field_reveal"]
    assert log.records[1][2]["requestId"] == "req-1"
    assert PLATE not in repr(log.records)
