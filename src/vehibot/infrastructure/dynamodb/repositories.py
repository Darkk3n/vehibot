"""DynamoDB implementations of the persistence ports (application/ports/repositories.py).

Keys follow docs/data-model.md. Every method takes the owner id from its arguments (which the
handler took from the authenticated message), so a caller can only reach its own partition.
Sensitive fields are stored as the SealedValue ciphertext; nothing here decrypts.
"""

from collections.abc import Sequence
from contextlib import suppress
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

from vehibot.application.errors import AlreadyExistsError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.repositories import DueItem
from vehibot.domain.entities.documents import InsurancePolicy, RegistrationCard
from vehibot.domain.entities.event import ServiceEvent
from vehibot.domain.entities.owner import Owner
from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.entities.vehicle import Vehicle
from vehibot.domain.services.maintenance import next_due
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.ids import EventId, UserId, VehicleId
from vehibot.domain.value_objects.interval import MaintenanceInterval
from vehibot.domain.value_objects.measures import Kilometers, Money
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField
from vehibot.infrastructure.dynamodb.table import DynamoTable, Key, Put

DUE = "DUE"


# ------------------------------------------------------------------- keys
def user_pk(owner_id: UserId) -> str:
    return f"USER#{owner_id}"


def profile_key(owner_id: UserId) -> Key:
    return Key(user_pk(owner_id), "PROFILE")


def channel_key(telegram_id: int) -> Key:
    return Key(f"CHANNEL#telegram#{telegram_id}", "IDENTITY")


def telegram_link_key(owner_id: UserId) -> Key:
    """Reverse of the channel identity: lets reminders find the owner's chat."""
    return Key(user_pk(owner_id), "CHANNEL#telegram")


def vehicle_key(owner_id: UserId, vehicle_id: VehicleId) -> Key:
    return Key(user_pk(owner_id), f"VEHICLE#{vehicle_id}")


def policy_key(owner_id: UserId, vehicle_id: VehicleId) -> Key:
    return Key(user_pk(owner_id), f"DOC#{vehicle_id}#POLICY")


def registration_key(owner_id: UserId, vehicle_id: VehicleId) -> Key:
    return Key(user_pk(owner_id), f"DOC#{vehicle_id}#REGISTRATION")


def event_key(event: ServiceEvent) -> Key:
    sk = f"EVENT#{event.vehicle_id}#{event.occurred_on.isoformat()}#{event.event_id}"
    return Key(user_pk(event.owner_id), sk)


def plan_key(owner_id: UserId, vehicle_id: VehicleId, kind: MaintenanceKind) -> Key:
    return Key(user_pk(owner_id), f"PLAN#{vehicle_id}#{kind.value}")


def due_sk(due_on: date, owner_id: UserId, vehicle_id: VehicleId) -> str:
    return f"{due_on.isoformat()}#{owner_id}#{vehicle_id}"


def _gsi1(due_on: date | None, owner_id: UserId, vehicle_id: VehicleId) -> dict[str, str | None]:
    """GSI1 keys while there is a due date; None removes them (the index is sparse)."""
    if due_on is None:
        return {"GSI1PK": None, "GSI1SK": None}
    return {"GSI1PK": DUE, "GSI1SK": due_sk(due_on, owner_id, vehicle_id)}


# ---------------------------------------------------------------- helpers
def _seal(item: dict[str, Any], attribute: str, kind: SensitiveField) -> SealedValue | None:
    raw = item.get(attribute)
    return SealedValue(kind, raw) if raw is not None else None


def _ct(value: SealedValue | None) -> bytes | None:
    return value.ciphertext if value is not None else None


def _day(item: dict[str, Any], attribute: str) -> date | None:
    raw = item.get(attribute)
    return date.fromisoformat(raw) if raw is not None else None


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def _km(item: dict[str, Any], attribute: str) -> Kilometers | None:
    raw = item.get(attribute)
    return Kilometers(int(raw)) if raw is not None else None


def _km_value(value: Kilometers | None) -> int | None:
    return value.value if value is not None else None


# ----------------------------------------------------------------- owners
class DynamoOwnerRepository:
    def __init__(self, table: DynamoTable) -> None:
        self._table = table
        # Owners whose Telegram link is known to exist, per Lambda container, so the backfill
        # costs one read per owner and container instead of one per message.
        self._linked: set[UserId] = set()

    def get(self, owner_id: UserId) -> Owner | None:
        item = self._table.get(profile_key(owner_id))
        return _owner(item) if item is not None else None

    def find_by_telegram_id(self, telegram_id: int) -> Owner | None:
        identity = self._table.get(channel_key(telegram_id))
        if identity is None:
            return None
        return self.get(UserId(identity["userId"]))

    def add(self, owner: Owner, telegram_id: int, ctx: RequestContext) -> Owner:
        # Before registration the request has no actor; the new owner is the creator.
        created_by = str(owner.user_id)
        self._table.create_all(
            [
                Put(profile_key(owner.user_id), _owner_attributes(owner), created_by),
                Put(
                    channel_key(telegram_id),
                    {"entity": "channel_identity", "userId": str(owner.user_id)},
                    created_by,
                ),
                Put(telegram_link_key(owner.user_id), _link_attributes(telegram_id), created_by),
            ],
            ctx,
        )
        return _with_version(owner, 1)

    def telegram_chat_for(self, owner_id: UserId) -> int | None:
        item = self._table.get(telegram_link_key(owner_id))
        return int(item["telegramId"]) if item is not None else None

    def link_telegram(self, owner_id: UserId, telegram_id: int, ctx: RequestContext) -> None:
        if owner_id in self._linked:
            return
        key = telegram_link_key(owner_id)
        if self._table.get(key) is None:
            with suppress(AlreadyExistsError):  # another message linked it first
                self._table.create(key, _link_attributes(telegram_id), ctx)
        self._linked.add(owner_id)

    def update(self, owner: Owner, expected_version: int, ctx: RequestContext) -> Owner:
        version = self._table.update(
            profile_key(owner.user_id), _owner_attributes(owner), expected_version, ctx
        )
        return _with_version(owner, version)


def _link_attributes(telegram_id: int) -> dict[str, object]:
    # A private chat's id is the user's id, so this is also where reminders are sent.
    return {"entity": "channel_link", "channel": "telegram", "telegramId": telegram_id}


def _owner_attributes(owner: Owner) -> dict[str, object]:
    return {"entity": "owner", "displayName": owner.display_name, "timezone": owner.timezone}


def _owner(item: dict[str, Any]) -> Owner:
    return Owner(
        user_id=UserId(item["PK"].removeprefix("USER#")),
        display_name=item["displayName"],
        timezone=item["timezone"],
        version=item["version"],
    )


# --------------------------------------------------------------- vehicles
class DynamoVehicleRepository:
    def __init__(self, table: DynamoTable) -> None:
        self._table = table

    def get(self, owner_id: UserId, vehicle_id: VehicleId) -> Vehicle | None:
        item = self._table.get(vehicle_key(owner_id, vehicle_id))
        return _vehicle(item) if item is not None else None

    def list_for_owner(self, owner_id: UserId) -> Sequence[Vehicle]:
        return [_vehicle(i) for i in self._table.query_prefix(user_pk(owner_id), "VEHICLE#")]

    def add(self, vehicle: Vehicle, ctx: RequestContext) -> Vehicle:
        key = vehicle_key(vehicle.owner_id, vehicle.vehicle_id)
        version = self._table.create(key, _vehicle_attributes(vehicle), ctx)
        return _with_version(vehicle, version)

    def update(self, vehicle: Vehicle, expected_version: int, ctx: RequestContext) -> Vehicle:
        key = vehicle_key(vehicle.owner_id, vehicle.vehicle_id)
        version = self._table.update(key, _vehicle_attributes(vehicle), expected_version, ctx)
        return _with_version(vehicle, version)

    def soft_delete(
        self, owner_id: UserId, vehicle_id: VehicleId, expected_version: int, ctx: RequestContext
    ) -> None:
        """Soft-delete the vehicle, then take its plans and documents out of GSI1 so the
        reminders stop. They stay readable by key; only the due-date index forgets them."""
        self._table.soft_delete(vehicle_key(owner_id, vehicle_id), expected_version, ctx)
        pk = user_pk(owner_id)
        for prefix in (f"PLAN#{vehicle_id}#", f"DOC#{vehicle_id}#"):
            for item in self._table.query_prefix(pk, prefix):
                if "GSI1PK" in item:
                    self._table.update(
                        Key(pk, item["SK"]),
                        {"GSI1PK": None, "GSI1SK": None},
                        item["version"],
                        ctx,
                    )


def _vehicle_attributes(vehicle: Vehicle) -> dict[str, object]:
    return {
        "entity": "vehicle",
        "alias": vehicle.alias,
        "aliasKey": vehicle.alias_key,
        "make": vehicle.make,
        "model": vehicle.model,
        "year": vehicle.year,
        "odometerKm": vehicle.odometer.value,
        "odometerUpdatedOn": _iso(vehicle.odometer_updated_on),
        "plate_ct": _ct(vehicle.plate),
        "vin_ct": _ct(vehicle.vin),
        "vin_last4": vehicle.vin_last4,
    }


def _vehicle(item: dict[str, Any]) -> Vehicle:
    return Vehicle(
        vehicle_id=VehicleId(item["SK"].removeprefix("VEHICLE#")),
        owner_id=UserId(item["PK"].removeprefix("USER#")),
        alias=item["alias"],
        make=item["make"],
        model=item["model"],
        year=item["year"],
        odometer=Kilometers(item["odometerKm"]),
        odometer_updated_on=_day(item, "odometerUpdatedOn"),
        plate=_seal(item, "plate_ct", SensitiveField.PLATE),
        vin=_seal(item, "vin_ct", SensitiveField.VIN),
        vin_last4=item.get("vin_last4"),
        version=item["version"],
    )


# -------------------------------------------------------------- documents
class DynamoDocumentRepository:
    def __init__(self, table: DynamoTable) -> None:
        self._table = table

    def get_policy(self, owner_id: UserId, vehicle_id: VehicleId) -> InsurancePolicy | None:
        item = self._table.get(policy_key(owner_id, vehicle_id))
        return _policy(item) if item is not None else None

    def save_policy(
        self, policy: InsurancePolicy, expected_version: int | None, ctx: RequestContext
    ) -> InsurancePolicy:
        attributes: dict[str, object] = {
            "entity": "insurance_policy",
            "insurer": policy.insurer,
            "policy_number_ct": policy.number.ciphertext,
            "startsOn": policy.starts_on.isoformat(),
            "expiresOn": policy.expires_on.isoformat(),
            "lastNotifiedOn": _iso(policy.last_notified_on),
            **_gsi1(policy.expires_on, policy.owner_id, policy.vehicle_id),
        }
        key = policy_key(policy.owner_id, policy.vehicle_id)
        version = self._save(key, attributes, expected_version, ctx)
        return _with_version(policy, version)

    def get_registration(self, owner_id: UserId, vehicle_id: VehicleId) -> RegistrationCard | None:
        item = self._table.get(registration_key(owner_id, vehicle_id))
        return _registration(item) if item is not None else None

    def save_registration(
        self, card: RegistrationCard, expected_version: int | None, ctx: RequestContext
    ) -> RegistrationCard:
        attributes: dict[str, object] = {
            "entity": "registration_card",
            "registration_number_ct": card.number.ciphertext,
            "issuedOn": _iso(card.issued_on),
            "expiresOn": _iso(card.expires_on),
            "lastNotifiedOn": _iso(card.last_notified_on),
            **_gsi1(card.expires_on, card.owner_id, card.vehicle_id),
        }
        key = registration_key(card.owner_id, card.vehicle_id)
        version = self._save(key, attributes, expected_version, ctx)
        return _with_version(card, version)

    def _save(
        self,
        key: Key,
        attributes: dict[str, object],
        expected_version: int | None,
        ctx: RequestContext,
    ) -> int:
        if expected_version is None:
            return self._table.create(key, attributes, ctx)
        return self._table.update(key, attributes, expected_version, ctx)


def _owner_vehicle(item: dict[str, Any]) -> tuple[UserId, VehicleId]:
    vehicle_id = item["SK"].split("#")[1]
    return UserId(item["PK"].removeprefix("USER#")), VehicleId(vehicle_id)


def _policy(item: dict[str, Any]) -> InsurancePolicy:
    owner_id, vehicle_id = _owner_vehicle(item)
    return InsurancePolicy(
        owner_id=owner_id,
        vehicle_id=vehicle_id,
        insurer=item["insurer"],
        number=SealedValue(SensitiveField.POLICY_NUMBER, item["policy_number_ct"]),
        starts_on=date.fromisoformat(item["startsOn"]),
        expires_on=date.fromisoformat(item["expiresOn"]),
        last_notified_on=_day(item, "lastNotifiedOn"),
        version=item["version"],
    )


def _registration(item: dict[str, Any]) -> RegistrationCard:
    owner_id, vehicle_id = _owner_vehicle(item)
    return RegistrationCard(
        owner_id=owner_id,
        vehicle_id=vehicle_id,
        number=SealedValue(SensitiveField.REGISTRATION_NUMBER, item["registration_number_ct"]),
        issued_on=_day(item, "issuedOn"),
        expires_on=_day(item, "expiresOn"),
        last_notified_on=_day(item, "lastNotifiedOn"),
        version=item["version"],
    )


# ----------------------------------------------------------------- events
class DynamoEventRepository:
    def __init__(self, table: DynamoTable) -> None:
        self._table = table

    def add(self, event: ServiceEvent, ctx: RequestContext) -> ServiceEvent:
        attributes: dict[str, object] = {
            "entity": "service_event",
            "eventId": str(event.event_id),
            "occurredOn": event.occurred_on.isoformat(),
            "description": event.description,
            "kind": event.kind.value if event.kind is not None else None,
            "odometerKm": _km_value(event.odometer),
            "costMxn": event.cost.amount if event.cost is not None else None,
        }
        self._table.create(event_key(event), attributes, ctx)
        return event

    def list_for_vehicle(
        self, owner_id: UserId, vehicle_id: VehicleId, limit: int = 20
    ) -> Sequence[ServiceEvent]:
        items = self._table.query_prefix(
            user_pk(owner_id), f"EVENT#{vehicle_id}#", newest_first=True, limit=limit
        )
        return [_event(i) for i in items]


def _event(item: dict[str, Any]) -> ServiceEvent:
    owner_id, vehicle_id = _owner_vehicle(item)
    cost = item.get("costMxn")
    kind = item.get("kind")
    return ServiceEvent(
        event_id=EventId(item["eventId"]),
        owner_id=owner_id,
        vehicle_id=vehicle_id,
        occurred_on=date.fromisoformat(item["occurredOn"]),
        description=item["description"],
        kind=MaintenanceKind(kind) if kind is not None else None,
        odometer=_km(item, "odometerKm"),
        cost=Money(Decimal(cost)) if cost is not None else None,
    )


# ------------------------------------------------------------------ plans
class DynamoPlanRepository:
    def __init__(self, table: DynamoTable) -> None:
        self._table = table

    def get(
        self, owner_id: UserId, vehicle_id: VehicleId, kind: MaintenanceKind
    ) -> MaintenancePlan | None:
        item = self._table.get(plan_key(owner_id, vehicle_id, kind))
        return _plan(item) if item is not None else None

    def list_for_vehicle(
        self, owner_id: UserId, vehicle_id: VehicleId
    ) -> Sequence[MaintenancePlan]:
        items = self._table.query_prefix(user_pk(owner_id), f"PLAN#{vehicle_id}#")
        return [_plan(i) for i in items]

    def save(
        self, plan: MaintenancePlan, expected_version: int | None, ctx: RequestContext
    ) -> MaintenancePlan:
        attributes: dict[str, object] = {
            "entity": "maintenance_plan",
            "kind": plan.kind.value,
            "intervalKm": _km_value(plan.interval.km),
            "intervalMonths": plan.interval.months,
            "lastDoneOn": _iso(plan.last_done_on),
            "lastDoneKm": _km_value(plan.last_done_km),
            "lastNotifiedOn": _iso(plan.last_notified_on),
            **_gsi1(next_due(plan).on, plan.owner_id, plan.vehicle_id),
        }
        key = plan_key(plan.owner_id, plan.vehicle_id, plan.kind)
        if expected_version is None:
            version = self._table.create(key, attributes, ctx)
        else:
            version = self._table.update(key, attributes, expected_version, ctx)
        return _with_version(plan, version)


def _plan(item: dict[str, Any]) -> MaintenancePlan:
    owner_id, vehicle_id = _owner_vehicle(item)
    return MaintenancePlan(
        owner_id=owner_id,
        vehicle_id=vehicle_id,
        kind=MaintenanceKind(item["kind"]),
        interval=MaintenanceInterval(km=_km(item, "intervalKm"), months=item.get("intervalMonths")),
        last_done_on=_day(item, "lastDoneOn"),
        last_done_km=_km(item, "lastDoneKm"),
        last_notified_on=_day(item, "lastNotifiedOn"),
        version=item["version"],
    )


# -------------------------------------------------------------- due items
class DynamoDueItemsQuery:
    """GSI1 reads for the reminders function. `end` is inclusive (the `#~` suffix)."""

    def __init__(self, table: DynamoTable) -> None:
        self._table = table

    def due_between(self, start: date, end: date) -> Sequence[MaintenancePlan]:
        return [_plan(i) for i in self._due(start, end) if i["SK"].startswith("PLAN#")]

    def documents_due_between(
        self, start: date, end: date
    ) -> Sequence[InsurancePolicy | RegistrationCard]:
        found: list[InsurancePolicy | RegistrationCard] = []
        for item in self._due(start, end):
            if item["SK"].endswith("#POLICY"):
                found.append(_policy(item))
            elif item["SK"].endswith("#REGISTRATION"):
                found.append(_registration(item))
        return found

    def current(self, item: DueItem) -> DueItem | None:
        stored = self._table.get(_due_key(item))  # consistent read
        if stored is None:
            return None
        if isinstance(item, MaintenancePlan):
            return _plan(stored)
        return _policy(stored) if isinstance(item, InsurancePolicy) else _registration(stored)

    def mark_notified(self, item: DueItem, on: date, ctx: RequestContext) -> None:
        self._table.update(_due_key(item), {"lastNotifiedOn": on.isoformat()}, item.version, ctx)

    def _due(self, start: date, end: date) -> list[dict[str, Any]]:
        return self._table.query_due(start.isoformat(), f"{end.isoformat()}#~")


def _due_key(item: DueItem) -> Key:
    if isinstance(item, MaintenancePlan):
        return plan_key(item.owner_id, item.vehicle_id, item.kind)
    if isinstance(item, InsurancePolicy):
        return policy_key(item.owner_id, item.vehicle_id)
    return registration_key(item.owner_id, item.vehicle_id)


def _with_version[T: (Owner, Vehicle, InsurancePolicy, RegistrationCard, MaintenancePlan)](
    entity: T, version: int
) -> T:
    """The entity as stored: same values, the version the table now holds."""
    return replace(entity, version=version)
