"""DynamoDB repositories against moto's in-memory DynamoDB (same keys and GSI as template.yaml)."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import boto3
import pytest
from moto import mock_aws

from vehibot.application.errors import AlreadyExistsError, NotFoundError, VersionConflictError
from vehibot.application.ports.context import RequestContext
from vehibot.domain.entities.documents import InsurancePolicy, RegistrationCard
from vehibot.domain.entities.event import ServiceEvent
from vehibot.domain.entities.owner import Owner
from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.entities.vehicle import Vehicle
from vehibot.domain.services.maintenance import DEFAULT_INTERVALS
from vehibot.domain.value_objects.enums import MaintenanceKind, Source
from vehibot.domain.value_objects.ids import EventId, UserId, VehicleId
from vehibot.domain.value_objects.measures import Kilometers, Money
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField
from vehibot.infrastructure.dynamodb import (
    DynamoDocumentRepository,
    DynamoDueItemsQuery,
    DynamoEventRepository,
    DynamoOwnerRepository,
    DynamoPlanRepository,
    DynamoTable,
    DynamoVehicleRepository,
)
from vehibot.infrastructure.dynamodb.table import Key
from vehibot.infrastructure.system import UlidGenerator

TABLE = "vehibot-test"
OWNER = UserId("01JF0000000000000000000001")
OTHER = UserId("01JF0000000000000000000009")
CAR = VehicleId("01JF00000000000000000000A1")
CTX = RequestContext(source=Source.TELEGRAM, request_id="req-1", actor=OWNER, update_id=7)
NEW_USER_CTX = RequestContext(source=Source.TELEGRAM, request_id="req-0", update_id=6)
TELEGRAM_ID = 123456789


class FixedClock:
    def now(self) -> datetime:
        return datetime(2026, 12, 13, 18, 0, tzinfo=UTC)

    def today(self, timezone: str = "America/Mexico_City") -> date:
        return date(2026, 12, 13)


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
                {"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        yield ddb


@pytest.fixture
def table(client: Any) -> DynamoTable:
    return DynamoTable(client, TABLE, FixedClock())


def raw_item(client: Any, pk: str, sk: str) -> dict[str, Any]:
    item: dict[str, Any] = client.get_item(TableName=TABLE, Key={"PK": {"S": pk}, "SK": {"S": sk}})[
        "Item"
    ]
    return item


def a_vehicle(**changes: Any) -> Vehicle:
    values: dict[str, Any] = {
        "vehicle_id": CAR,
        "owner_id": OWNER,
        "alias": "Vocho",
        "make": "Volkswagen",
        "model": "Sedán",
        "year": 1998,
        "odometer": Kilometers(150_000),
        "plate": SealedValue(SensitiveField.PLATE, b"\x01cipher-plate"),
        "vin": SealedValue(SensitiveField.VIN, b"\x02cipher-vin"),
        "vin_last4": "1234",
    }
    return Vehicle(**{**values, **changes})


# ------------------------------------------------------------------ owners
def test_owner_add_writes_profile_and_identity_with_audit_fields(
    client: Any, table: DynamoTable
) -> None:
    repo = DynamoOwnerRepository(table)
    stored = repo.add(Owner(OWNER, "Francisco"), TELEGRAM_ID, NEW_USER_CTX)

    assert stored.version == 1
    assert repo.find_by_telegram_id(TELEGRAM_ID) == stored
    profile = raw_item(client, f"USER#{OWNER}", "PROFILE")
    assert profile["createdBy"] == {"S": str(OWNER)}  # the new owner, never the Telegram id
    assert profile["source"] == {"S": "telegram"}
    assert profile["requestId"] == {"S": "req-0"}
    assert profile["createdAt"] == {"S": "2026-12-13T18:00:00+00:00"}
    assert str(TELEGRAM_ID) not in str(profile)


def test_owner_add_twice_fails_and_writes_nothing_new(table: DynamoTable) -> None:
    repo = DynamoOwnerRepository(table)
    repo.add(Owner(OWNER, "Francisco"), TELEGRAM_ID, NEW_USER_CTX)
    with pytest.raises(AlreadyExistsError):
        repo.add(Owner(OTHER, "Otro"), TELEGRAM_ID, NEW_USER_CTX)
    assert repo.get(OTHER) is None


def test_unknown_telegram_id_is_none(table: DynamoTable) -> None:
    assert DynamoOwnerRepository(table).find_by_telegram_id(42) is None


# ---------------------------------------------------------------- vehicles
def test_vehicle_round_trip_keeps_ciphertext_only(client: Any, table: DynamoTable) -> None:
    repo = DynamoVehicleRepository(table)
    stored = repo.add(a_vehicle(), CTX)

    assert repo.get(OWNER, CAR) == stored
    item = raw_item(client, f"USER#{OWNER}", f"VEHICLE#{CAR}")
    assert item["plate_ct"] == {"B": b"\x01cipher-plate"}
    assert item["vin_last4"] == {"S": "1234"}
    assert item["version"] == {"N": "1"}


def test_vehicle_update_requires_the_read_version(table: DynamoTable) -> None:
    repo = DynamoVehicleRepository(table)
    v1 = repo.add(a_vehicle(), CTX)
    v2 = repo.update(v1.with_odometer(Kilometers(151_000), date(2026, 12, 13)), 1, CTX)

    assert v2.version == 2
    assert repo.get(OWNER, CAR) == v2
    with pytest.raises(VersionConflictError):
        repo.update(v1, 1, CTX)


def test_vehicle_update_can_clear_a_sealed_field(client: Any, table: DynamoTable) -> None:
    repo = DynamoVehicleRepository(table)
    repo.add(a_vehicle(), CTX)
    repo.update(a_vehicle(plate=None), 1, CTX)
    assert "plate_ct" not in raw_item(client, f"USER#{OWNER}", f"VEHICLE#{CAR}")


def test_soft_deleted_vehicle_disappears_but_is_kept(client: Any, table: DynamoTable) -> None:
    repo = DynamoVehicleRepository(table)
    repo.add(a_vehicle(), CTX)
    repo.soft_delete(OWNER, CAR, 1, CTX)

    assert repo.get(OWNER, CAR) is None
    assert repo.list_for_owner(OWNER) == []
    assert "deletedAt" in raw_item(client, f"USER#{OWNER}", f"VEHICLE#{CAR}")
    with pytest.raises(NotFoundError):
        repo.update(a_vehicle(), 2, CTX)


def test_other_owner_cannot_read_or_update(table: DynamoTable) -> None:
    repo = DynamoVehicleRepository(table)
    repo.add(a_vehicle(), CTX)
    assert repo.get(OTHER, CAR) is None
    assert repo.list_for_owner(OTHER) == []
    with pytest.raises(NotFoundError):
        repo.update(a_vehicle(owner_id=OTHER), 1, CTX)


def test_list_for_owner_only_returns_vehicles(table: DynamoTable) -> None:
    DynamoOwnerRepository(table).add(Owner(OWNER, "Francisco"), TELEGRAM_ID, NEW_USER_CTX)
    repo = DynamoVehicleRepository(table)
    second = VehicleId("01JF00000000000000000000A2")
    repo.add(a_vehicle(), CTX)
    repo.add(a_vehicle(vehicle_id=second, alias="Tsuru"), CTX)
    assert [v.alias for v in repo.list_for_owner(OWNER)] == ["Vocho", "Tsuru"]


# --------------------------------------------------------------- documents
def test_policy_is_indexed_by_expiry(client: Any, table: DynamoTable) -> None:
    repo = DynamoDocumentRepository(table)
    policy = InsurancePolicy(
        OWNER,
        CAR,
        "Qualitas",
        SealedValue(SensitiveField.POLICY_NUMBER, b"ct-policy"),
        date(2026, 1, 1),
        date(2026, 12, 20),
    )
    stored = repo.save_policy(policy, None, CTX)

    assert repo.get_policy(OWNER, CAR) == stored
    item = raw_item(client, f"USER#{OWNER}", f"DOC#{CAR}#POLICY")
    assert item["GSI1PK"] == {"S": "DUE"}
    assert item["GSI1SK"] == {"S": f"2026-12-20#{OWNER}#{CAR}"}
    with pytest.raises(AlreadyExistsError):
        repo.save_policy(policy, None, CTX)


def test_registration_without_expiry_leaves_the_index(client: Any, table: DynamoTable) -> None:
    repo = DynamoDocumentRepository(table)
    sealed = SealedValue(SensitiveField.REGISTRATION_NUMBER, b"ct-reg")
    repo.save_registration(
        RegistrationCard(OWNER, CAR, sealed, expires_on=date(2027, 1, 1)), None, CTX
    )
    stored = repo.save_registration(RegistrationCard(OWNER, CAR, sealed), 1, CTX)

    assert stored.version == 2
    assert repo.get_registration(OWNER, CAR) == stored
    item = raw_item(client, f"USER#{OWNER}", f"DOC#{CAR}#REGISTRATION")
    assert "GSI1PK" not in item
    assert "GSI1SK" not in item


# ------------------------------------------------------------------ events
def test_events_newest_first_with_limit(table: DynamoTable) -> None:
    repo = DynamoEventRepository(table)
    ids = UlidGenerator()
    for day in (1, 15, 10):
        repo.add(
            ServiceEvent(
                EventId(ids.new_ulid()),
                OWNER,
                CAR,
                date(2026, 11, day),
                f"Servicio {day}",
                kind=MaintenanceKind.OIL_CHANGE,
                odometer=Kilometers(140_000 + day),
                cost=Money(Decimal("1250.50")),
            ),
            CTX,
        )
    events = repo.list_for_vehicle(OWNER, CAR, limit=2)
    assert [e.occurred_on.day for e in events] == [15, 10]
    assert events[0].cost == Money(Decimal("1250.50"))
    assert events[0].odometer == Kilometers(140_015)


# ------------------------------------------------------- plans and due items
def test_plan_due_date_drives_gsi1_and_due_query(table: DynamoTable) -> None:
    plans = DynamoPlanRepository(table)
    oil = MaintenancePlan(
        OWNER,
        CAR,
        MaintenanceKind.OIL_CHANGE,
        DEFAULT_INTERVALS[MaintenanceKind.OIL_CHANGE],
        last_done_on=date(2026, 6, 20),  # due 2026-12-20
        last_done_km=Kilometers(140_000),
    )
    rotation = MaintenancePlan(  # km only: never in GSI1
        OWNER,
        CAR,
        MaintenanceKind.TIRE_ROTATION,
        DEFAULT_INTERVALS[MaintenanceKind.TIRE_ROTATION],
        last_done_km=Kilometers(140_000),
    )
    stored = plans.save(oil, None, CTX)
    plans.save(rotation, None, CTX)
    DynamoDocumentRepository(table).save_policy(
        InsurancePolicy(
            OWNER,
            CAR,
            "GNP",
            SealedValue(SensitiveField.POLICY_NUMBER, b"ct"),
            date(2026, 1, 1),
            date(2026, 12, 28),  # day 15 of the window: kept by the #~ suffix
        ),
        None,
        CTX,
    )

    due = DynamoDueItemsQuery(table)
    assert due.due_between(date(2026, 12, 13), date(2026, 12, 28)) == [stored]
    documents = due.documents_due_between(date(2026, 12, 13), date(2026, 12, 28))
    assert [d.expires_on for d in documents] == [date(2026, 12, 28)]
    assert due.due_between(date(2026, 12, 21), date(2027, 1, 5)) == []
    assert len(plans.list_for_vehicle(OWNER, CAR)) == 2


def test_resetting_a_plan_moves_its_due_date(client: Any, table: DynamoTable) -> None:
    plans = DynamoPlanRepository(table)
    interval = DEFAULT_INTERVALS[MaintenanceKind.BATTERY]
    plan = MaintenancePlan(
        OWNER, CAR, MaintenanceKind.BATTERY, interval, last_done_on=date(2024, 1, 10)
    )
    plans.save(plan, None, CTX)
    plans.save(
        MaintenancePlan(OWNER, CAR, MaintenanceKind.BATTERY, interval, date(2026, 12, 13)),
        1,
        CTX,
    )
    item = raw_item(client, f"USER#{OWNER}", f"PLAN#{CAR}#battery")
    assert item["GSI1SK"] == {"S": f"2029-12-13#{OWNER}#{CAR}"}


def test_deleting_a_vehicle_stops_its_reminders(table: DynamoTable) -> None:
    DynamoVehicleRepository(table).add(a_vehicle(), CTX)
    interval = DEFAULT_INTERVALS[MaintenanceKind.BATTERY]
    plans = DynamoPlanRepository(table)
    plans.save(
        MaintenancePlan(OWNER, CAR, MaintenanceKind.BATTERY, interval, date(2023, 12, 20)),
        None,
        CTX,
    )
    DynamoDocumentRepository(table).save_policy(
        InsurancePolicy(
            OWNER,
            CAR,
            "GNP",
            SealedValue(SensitiveField.POLICY_NUMBER, b"ct"),
            date(2026, 1, 1),
            date(2026, 12, 20),
        ),
        None,
        CTX,
    )
    due = DynamoDueItemsQuery(table)
    assert len(due.due_between(date(2026, 12, 13), date(2026, 12, 28))) == 1

    DynamoVehicleRepository(table).soft_delete(OWNER, CAR, 1, CTX)

    assert due.due_between(date(2026, 12, 13), date(2026, 12, 28)) == []
    assert due.documents_due_between(date(2026, 12, 13), date(2026, 12, 28)) == []
    assert plans.get(OWNER, CAR, MaintenanceKind.BATTERY) is not None  # kept, just not due


# ------------------------------------------------------------------- guards
def test_repositories_cannot_set_audit_attributes(table: DynamoTable) -> None:
    with pytest.raises(ValueError, match="version"):
        table.create(Key("USER#x", "Y"), {"version": 9}, CTX)


def test_ulids_are_valid_and_sortable() -> None:
    ids = UlidGenerator()
    first, second = ids.new_ulid(), ids.new_ulid()
    UserId(first)  # validates the format
    assert len(first) == 26
    assert first[:10] <= second[:10]


# ------------------------------------------------------- reminders support
SCHED_CTX = RequestContext(source=Source.SCHEDULER, request_id="sched-1")


def test_owner_add_writes_the_reverse_telegram_link(client: Any, table: DynamoTable) -> None:
    repo = DynamoOwnerRepository(table)
    repo.add(Owner(OWNER, "Francisco"), TELEGRAM_ID, NEW_USER_CTX)

    assert repo.telegram_chat_for(OWNER) == TELEGRAM_ID
    assert repo.telegram_chat_for(OTHER) is None
    link = raw_item(client, f"USER#{OWNER}", "CHANNEL#telegram")
    assert link["entity"] == {"S": "channel_link"}
    assert link["createdBy"] == {"S": str(OWNER)}
    assert "GSI1PK" not in link
    assert DynamoVehicleRepository(table).list_for_owner(OWNER) == []


def test_link_telegram_backfills_once_and_never_overwrites(table: DynamoTable) -> None:
    repo = DynamoOwnerRepository(table)
    repo.link_telegram(OWNER, TELEGRAM_ID, CTX)
    repo.link_telegram(OWNER, 555, CTX)  # an existing link is kept

    assert repo.telegram_chat_for(OWNER) == TELEGRAM_ID


def test_mark_notified_sets_only_last_notified_on(client: Any, table: DynamoTable) -> None:
    plans = DynamoPlanRepository(table)
    oil = plans.save(
        MaintenancePlan(
            OWNER,
            CAR,
            MaintenanceKind.OIL_CHANGE,
            DEFAULT_INTERVALS[MaintenanceKind.OIL_CHANGE],
            last_done_on=date(2026, 6, 20),
            last_done_km=Kilometers(140_000),
        ),
        None,
        CTX,
    )
    due = DynamoDueItemsQuery(table)
    due.mark_notified(oil, date(2026, 12, 13), SCHED_CTX)

    stored = plans.get(OWNER, CAR, MaintenanceKind.OIL_CHANGE)
    assert stored == replace(oil, last_notified_on=date(2026, 12, 13), version=2)
    item = raw_item(client, f"USER#{OWNER}", f"PLAN#{CAR}#oil_change")
    assert item["updatedBy"] == {"S": "scheduler"}
    assert item["source"] == {"S": "scheduler"}
    assert item["GSI1SK"] == {"S": f"2026-12-20#{OWNER}#{CAR}"}  # still due, still indexed
    with pytest.raises(VersionConflictError):
        due.mark_notified(oil, date(2026, 12, 14), SCHED_CTX)  # stale version


def test_documents_keep_last_notified_on(table: DynamoTable) -> None:
    docs = DynamoDocumentRepository(table)
    policy = docs.save_policy(
        InsurancePolicy(
            OWNER,
            CAR,
            "GNP",
            SealedValue(SensitiveField.POLICY_NUMBER, b"ct"),
            date(2026, 1, 1),
            date(2026, 12, 20),
        ),
        None,
        CTX,
    )
    card = docs.save_registration(
        RegistrationCard(
            OWNER,
            CAR,
            SealedValue(SensitiveField.REGISTRATION_NUMBER, b"ct-reg"),
            expires_on=date(2026, 12, 22),
        ),
        None,
        CTX,
    )
    due = DynamoDueItemsQuery(table)
    due.mark_notified(policy, date(2026, 12, 13), SCHED_CTX)
    due.mark_notified(card, date(2026, 12, 13), SCHED_CTX)

    found = due.documents_due_between(date.min, date(2026, 12, 28))
    assert {d.last_notified_on for d in found} == {date(2026, 12, 13)}
    assert docs.get_policy(OWNER, CAR) == replace(
        policy, last_notified_on=date(2026, 12, 13), version=2
    )


def test_current_rereads_the_base_table(table: DynamoTable) -> None:
    plans = DynamoPlanRepository(table)
    interval = DEFAULT_INTERVALS[MaintenanceKind.BATTERY]
    stored = plans.save(
        MaintenancePlan(OWNER, CAR, MaintenanceKind.BATTERY, interval, date(2024, 1, 10)),
        None,
        CTX,
    )
    renewed = plans.save(replace(stored, last_done_on=date(2026, 12, 13)), 1, CTX)
    due = DynamoDueItemsQuery(table)

    assert due.current(stored) == renewed
    policy = InsurancePolicy(
        OWNER,
        CAR,
        "GNP",
        SealedValue(SensitiveField.POLICY_NUMBER, b"ct"),
        date(2026, 1, 1),
        date(2026, 12, 20),
    )
    assert due.current(policy) is None  # never stored


def test_link_check_reads_once_per_owner_and_container(client: Any, table: DynamoTable) -> None:
    repo = DynamoOwnerRepository(table)
    repo.link_telegram(OWNER, TELEGRAM_ID, CTX)
    reads: list[object] = []
    original = table.get
    table.get = lambda key: reads.append(key) or original(key)  # type: ignore[method-assign]
    repo.link_telegram(OWNER, TELEGRAM_ID, CTX)
    assert reads == []
