"""DynamoWebLoginStore against moto's in-memory DynamoDB."""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import boto3
import pytest
from moto import mock_aws

from vehibot.application.ports.context import RequestContext
from vehibot.domain.value_objects.enums import Source
from vehibot.domain.value_objects.ids import UserId
from vehibot.infrastructure.dynamodb.table import DynamoTable, Key
from vehibot.infrastructure.dynamodb.web_login import DynamoWebLoginStore

TABLE = "vehibot-test"
NOW = datetime(2026, 12, 13, 18, 0, tzinfo=UTC)
OWNER = UserId("01JF0000000000000000000001")
TG_CTX = RequestContext(source=Source.TELEGRAM, request_id="req-1", actor=OWNER, update_id=7)
WEB_CTX = RequestContext(source=Source.WEB, request_id="api-1")


class MovableClock:
    def __init__(self) -> None:
        self.at = NOW

    def now(self) -> datetime:
        return self.at

    def today(self, timezone: str = "America/Mexico_City") -> date:
        return self.at.date()


@pytest.fixture
def clock() -> MovableClock:
    return MovableClock()


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, clock: MovableClock) -> Iterator[DynamoWebLoginStore]:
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
        yield DynamoWebLoginStore(DynamoTable(ddb, TABLE, clock), clock)


def test_code_is_consumed_once(store: DynamoWebLoginStore) -> None:
    store.save_code("h1", OWNER, NOW + timedelta(minutes=10), TG_CTX)
    assert store.consume_code("h1", WEB_CTX) == OWNER
    assert store.consume_code("h1", WEB_CTX) is None
    assert store.consume_code("unknown", WEB_CTX) is None


def test_expired_code_is_refused(store: DynamoWebLoginStore, clock: MovableClock) -> None:
    store.save_code("h1", OWNER, NOW + timedelta(minutes=10), TG_CTX)
    clock.at = NOW + timedelta(minutes=11)
    assert store.consume_code("h1", WEB_CTX) is None


def test_racing_consumers_only_one_wins(store: DynamoWebLoginStore) -> None:
    store.save_code("h1", OWNER, NOW + timedelta(minutes=10), TG_CTX)
    table: Any = store._table  # noqa: SLF001
    real_get = table.get
    first_read = real_get(Key("WEBCODE#h1", "CODE"))
    table.get = lambda key: first_read  # both requests read the unused code
    assert store.consume_code("h1", WEB_CTX) == OWNER
    assert store.consume_code("h1", WEB_CTX) is None  # version check stops the second


def test_session_lookup_respects_expiry(store: DynamoWebLoginStore, clock: MovableClock) -> None:
    store.save_session("t1", OWNER, NOW + timedelta(hours=12), WEB_CTX)
    assert store.session_owner("t1") == OWNER
    assert store.session_owner("t2") is None
    clock.at = NOW + timedelta(hours=13)
    assert store.session_owner("t1") is None
