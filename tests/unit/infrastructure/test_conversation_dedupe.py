"""Conversation store and webhook dedupe against moto's in-memory DynamoDB."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import boto3
import pytest
from moto import mock_aws

from vehibot.application.errors import VersionConflictError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import ChatTurn
from vehibot.domain.value_objects.enums import Source
from vehibot.domain.value_objects.ids import UserId
from vehibot.infrastructure.dynamodb.conversation import DynamoConversationStore
from vehibot.infrastructure.dynamodb.dedupe import EngineClaim, UpdateDeduper
from vehibot.infrastructure.dynamodb.table import DynamoTable, Key

TABLE = "vehibot-test"
NOW = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)
OWNER = UserId("01JF0000000000000000000001")
CTX = RequestContext(source=Source.TELEGRAM, request_id="req-1", actor=OWNER, update_id=7)
WEBHOOK_CTX = RequestContext(source=Source.TELEGRAM, request_id="req-w", update_id=900)
CHAT = "telegram#42"


class MovableClock:
    def __init__(self) -> None:
        self.at = NOW

    def now(self) -> datetime:
        return self.at

    def today(self, timezone: str = "America/Mexico_City") -> date:
        return self.at.date()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
        monkeypatch.setenv(name, "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        ddb = boto3.client("dynamodb", region_name="us-east-2")
        ddb.create_table(
            TableName=TABLE,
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
        yield ddb


@pytest.fixture
def clock() -> MovableClock:
    return MovableClock()


@pytest.fixture
def table(client: Any, clock: MovableClock) -> DynamoTable:
    return DynamoTable(client, TABLE, clock)


# --- dedupe ----------------------------------------------------------------------------------


def test_first_claim_wins_and_duplicates_are_refused(
    table: DynamoTable, clock: MovableClock
) -> None:
    deduper = UpdateDeduper(table, clock)
    assert deduper.claim(900, WEBHOOK_CTX) is True
    assert deduper.claim(900, WEBHOOK_CTX) is False
    item = table.get(Key("UPDATE#900", "DEDUPE"))
    assert item is not None
    assert item["status"] == "queued"
    assert item["ttl"] == int((NOW + timedelta(hours=24)).timestamp())
    assert item["createdBy"] == "telegram" and item["requestId"] == "req-w"


def test_failed_enqueue_can_be_claimed_again(table: DynamoTable, clock: MovableClock) -> None:
    deduper = UpdateDeduper(table, clock)
    assert deduper.claim(900, WEBHOOK_CTX)
    deduper.mark_failed(900, WEBHOOK_CTX)
    item = table.get(Key("UPDATE#900", "DEDUPE"))
    assert item is not None and item["status"] == "failed"
    assert deduper.claim(900, WEBHOOK_CTX) is True
    assert deduper.claim(900, WEBHOOK_CTX) is False


# --- conversation store -----------------------------------------------------------------------


def test_append_keeps_the_last_six_turns(table: DynamoTable, clock: MovableClock) -> None:
    store = DynamoConversationStore(table, clock)
    for i in range(4):
        store.append(CHAT, [ChatTurn("user", f"u{i}"), ChatTurn("assistant", f"a{i}")], CTX)
    assert [t.text for t in store.recent(CHAT)] == ["u1", "a1", "u2", "a2", "u3", "a3"]
    item = table.get(Key(f"CONV#{CHAT}", "TURNS"))
    assert item is not None
    assert item["version"] == 4 and item["createdBy"] == str(OWNER)
    assert item["ttl"] == int((NOW + timedelta(hours=1)).timestamp())


def test_expired_context_is_not_returned_or_extended(
    table: DynamoTable, clock: MovableClock
) -> None:
    store = DynamoConversationStore(table, clock)
    store.append(CHAT, [ChatTurn("user", "viejo")], CTX)
    clock.at = NOW + timedelta(hours=2)
    assert store.recent(CHAT) == []
    store.append(CHAT, [ChatTurn("user", "nuevo")], CTX)
    assert [t.text for t in store.recent(CHAT)] == ["nuevo"]


def test_unknown_conversation_is_empty(table: DynamoTable, clock: MovableClock) -> None:
    assert DynamoConversationStore(table, clock).recent("telegram#999") == []


def test_concurrent_write_is_retried_once(table: DynamoTable, clock: MovableClock) -> None:
    store = DynamoConversationStore(table, clock)
    store.append(CHAT, [ChatTurn("user", "a")], CTX)
    real_update = table.update
    calls = 0

    def racing_update(*args: Any, **kwargs: Any) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:  # another worker writes between our read and our write
            real_update(
                Key(f"CONV#{CHAT}", "TURNS"),
                {"turns": [{"role": "user", "text": "a"}, {"role": "user", "text": "b"}]},
                1,
                CTX,
            )
        return real_update(*args, **kwargs)

    table.update = racing_update  # type: ignore[method-assign]
    store.append(CHAT, [ChatTurn("user", "c")], CTX)
    assert [t.text for t in store.recent(CHAT)] == ["a", "b", "c"]


def test_repeated_conflicts_raise_version_conflict(table: DynamoTable, clock: MovableClock) -> None:
    store = DynamoConversationStore(table, clock)
    store.append(CHAT, [ChatTurn("user", "a")], CTX)

    def always_conflict(*args: Any, **kwargs: Any) -> int:
        raise VersionConflictError("changed")

    table.update = always_conflict  # type: ignore[method-assign]
    with pytest.raises(VersionConflictError):
        store.append(CHAT, [ChatTurn("user", "b")], CTX)


def test_engine_claims_each_update_once(table: DynamoTable, clock: MovableClock) -> None:
    claim = EngineClaim(table, clock)
    assert claim.first_time(900, WEBHOOK_CTX) is True
    assert claim.first_time(900, WEBHOOK_CTX) is False
    # Independent of the webhook's claim on the same update.
    assert UpdateDeduper(table, clock).claim(900, WEBHOOK_CTX) is True


def test_item_deleted_by_ttl_mid_write_is_recreated(
    client: Any, table: DynamoTable, clock: MovableClock
) -> None:
    store = DynamoConversationStore(table, clock)
    store.append(CHAT, [ChatTurn("user", "viejo")], CTX)
    clock.at = NOW + timedelta(hours=2)
    real_update = table.update

    def ttl_deletes_first(*args: Any, **kwargs: Any) -> int:
        # DynamoDB's TTL sweep removes the expired item after our read, before our update.
        client.delete_item(TableName=TABLE, Key=Key(f"CONV#{CHAT}", "TURNS").to_dynamo())
        table.update = real_update  # type: ignore[method-assign]
        return real_update(*args, **kwargs)

    table.update = ttl_deletes_first  # type: ignore[method-assign]
    store.append(CHAT, [ChatTurn("user", "nuevo")], CTX)
    assert [t.text for t in store.recent(CHAT)] == ["nuevo"]
