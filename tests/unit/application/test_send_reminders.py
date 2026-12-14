"""Daily reminders use case, with fake ports. Today is 2026-12-12 (FakeClock)."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import date

from app_fakes import NEW_OWNER, OWNER, FakeClock, FakeLogger

from vehibot.application.errors import VersionConflictError
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.repositories import DueItem
from vehibot.application.use_cases.send_reminders import SendReminders, reminder_text
from vehibot.domain.entities.documents import InsurancePolicy, RegistrationCard
from vehibot.domain.entities.owner import Owner
from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.entities.vehicle import Vehicle
from vehibot.domain.services.maintenance import DEFAULT_INTERVALS
from vehibot.domain.value_objects.enums import MaintenanceKind, Source
from vehibot.domain.value_objects.ids import UserId, VehicleId
from vehibot.domain.value_objects.measures import Kilometers
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField

CTX = RequestContext(source=Source.SCHEDULER, request_id="sched-1")
CAR = VehicleId("01JF00000000000000000000A1")
VAN = VehicleId("01JF00000000000000000000A2")
OTHER_CAR = VehicleId("01JF00000000000000000000B1")
TODAY = date(2026, 12, 12)


def plan(
    kind: MaintenanceKind, last_done: date, owner: UserId = OWNER, vehicle: VehicleId = CAR
) -> MaintenancePlan:
    return MaintenancePlan(
        owner_id=owner,
        vehicle_id=vehicle,
        kind=kind,
        interval=DEFAULT_INTERVALS[kind],
        last_done_on=last_done,
        last_done_km=Kilometers(50_000),
        version=3,
    )


def policy(expires: date, notified: date | None = None) -> InsurancePolicy:
    return InsurancePolicy(
        owner_id=OWNER,
        vehicle_id=CAR,
        insurer="GNP",
        number=SealedValue(SensitiveField.POLICY_NUMBER, b"ct"),
        starts_on=date(2025, 12, 20),
        expires_on=expires,
        last_notified_on=notified,
        version=2,
    )


def vehicle(vehicle_id: VehicleId, alias: str, owner: UserId = OWNER) -> Vehicle:
    return Vehicle(
        vehicle_id=vehicle_id,
        owner_id=owner,
        alias=alias,
        make="VW",
        model="Sedán",
        year=1998,
        odometer=Kilometers(55_000),
        plate=SealedValue(SensitiveField.PLATE, b"secret-ct"),
        version=1,
    )


class FakeDue:
    def __init__(
        self,
        plans: Sequence[MaintenancePlan] = (),
        documents: Sequence[InsurancePolicy | RegistrationCard] = (),
    ) -> None:
        self.plans = list(plans)
        self.documents = list(documents)
        self.marked: list[tuple[DueItem, date, RequestContext]] = []
        self.conflict_on: DueItem | None = None
        self.ranges: list[tuple[date, date]] = []
        self.fresh: dict[int, DueItem | None] = {}  # id(indexed item) -> base-table state

    def current(self, item: DueItem) -> DueItem | None:
        return self.fresh.get(id(item), item)

    def due_between(self, start: date, end: date) -> Sequence[MaintenancePlan]:
        self.ranges.append((start, end))
        return self.plans

    def documents_due_between(
        self, start: date, end: date
    ) -> Sequence[InsurancePolicy | RegistrationCard]:
        return self.documents

    def mark_notified(self, item: DueItem, on: date, ctx: RequestContext) -> None:
        if item == self.conflict_on:
            raise VersionConflictError("changed")
        self.marked.append((item, on, ctx))


class FakeVehicles:
    def __init__(self, vehicles: Sequence[Vehicle]) -> None:
        self.items = {(v.owner_id, v.vehicle_id): v for v in vehicles}

    def get(self, owner_id: UserId, vehicle_id: VehicleId) -> Vehicle | None:
        return self.items.get((owner_id, vehicle_id))


class FakeOwners:
    def __init__(self, chats: dict[UserId, int], zones: dict[UserId, str] | None = None) -> None:
        self.chats = chats
        self.zones = zones or {}

    def get(self, owner_id: UserId) -> Owner | None:
        zone = self.zones.get(owner_id)
        return Owner(owner_id, "Ana", timezone=zone) if zone else None

    def telegram_chat_for(self, owner_id: UserId) -> int | None:
        return self.chats.get(owner_id)


class FakeChannel:
    def __init__(self, fail_for: int | None = None) -> None:
        self.sent: list[tuple[int, str]] = []
        self.fail_for = fail_for

    def send_text(self, chat_id: int, text: str) -> None:
        if chat_id == self.fail_for:
            raise RuntimeError("telegram down")
        self.sent.append((chat_id, text))


def run(
    due: FakeDue,
    vehicles: Sequence[Vehicle] = (vehicle(CAR, "Vocho"),),
    chats: dict[UserId, int] | None = None,
    channel: FakeChannel | None = None,
    zones: dict[UserId, str] | None = None,
    clock: object | None = None,
) -> tuple[FakeChannel, FakeLogger, object]:
    channel = channel or FakeChannel()
    logger = FakeLogger()
    use_case = SendReminders(
        due,  # type: ignore[arg-type]
        FakeVehicles(vehicles),  # type: ignore[arg-type]
        FakeOwners({OWNER: 4242} if chats is None else chats, zones),  # type: ignore[arg-type]
        channel,
        clock or FakeClock(),  # type: ignore[arg-type]
        logger,
    )
    return channel, logger, use_case(CTX)


def test_due_plan_and_document_go_in_one_message_sorted_by_date() -> None:
    oil = plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 20))  # due 2026-12-20
    due = FakeDue([oil], [policy(date(2026, 12, 14))])
    channel, _, result = run(due)
    assert len(channel.sent) == 1
    chat_id, text = channel.sent[0]
    assert chat_id == 4242
    assert text.index("póliza de seguro") < text.index("cambio de aceite")
    assert "**Vocho**: póliza de seguro vence el 14 de diciembre de 2026 (en 2 días)" in text
    assert "cambio de aceite vence el 20 de diciembre de 2026 (en 8 días)" in text
    assert [m[0] for m in due.marked] == [due.documents[0], oil]
    assert all(on == TODAY and ctx.actor is None for _, on, ctx in due.marked)
    assert result.owners_notified == 1 and result.items_notified == 2  # type: ignore[attr-defined]


def test_query_has_no_lower_bound_and_reaches_one_day_past_the_window() -> None:
    due = FakeDue()
    run(due)  # 15 days plus one, for owners whose date is already tomorrow
    assert due.ranges == [(date.min, date(2026, 12, 28))]


def test_overdue_today_and_tomorrow_wording() -> None:
    lines = [
        plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 9)),  # due 12-09: 3 days late
        plan(MaintenanceKind.BATTERY, date(2023, 12, 12)),  # due today
        plan(MaintenanceKind.MAJOR_SERVICE, date(2024, 12, 13)),  # due tomorrow
    ]
    channel, _, _ = run(FakeDue(lines))
    text = channel.sent[0][1]
    assert "venció el 9 de diciembre de 2026 (hace 3 días)" in text
    assert "batería vence hoy" in text
    assert "servicio mayor vence mañana" in text


def test_items_reminded_this_week_or_far_off_are_left_out() -> None:
    recent = replace(
        plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 14)), last_notified_on=date(2026, 12, 8)
    )
    far = plan(MaintenanceKind.BATTERY, date(2024, 1, 1))  # due 2027-01-01
    doc = policy(date(2026, 12, 20), notified=date(2026, 12, 10))
    channel, _, result = run(FakeDue([recent, far], [doc]))
    assert channel.sent == []
    assert result.owners_notified == 0  # type: ignore[attr-defined]


def test_reminder_resent_after_seven_days() -> None:
    week_old = replace(
        plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 14)), last_notified_on=date(2026, 12, 5)
    )
    channel, _, _ = run(FakeDue([week_old]))
    assert len(channel.sent) == 1


def test_owners_get_separate_messages_and_vehicles_by_alias() -> None:
    mine = [
        plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15)),
        plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 16), vehicle=VAN),
    ]
    theirs = plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15), NEW_OWNER, OTHER_CAR)
    vehicles = [
        vehicle(CAR, "Vocho"),
        vehicle(VAN, "Combi"),
        vehicle(OTHER_CAR, "Tsuru", NEW_OWNER),
    ]
    channel, _, result = run(FakeDue([*mine, theirs]), vehicles, chats={OWNER: 1, NEW_OWNER: 2})
    assert sorted(chat for chat, _ in channel.sent) == [1, 2]
    by_chat = dict(channel.sent)
    assert "**Vocho**" in by_chat[1] and "**Combi**" in by_chat[1] and "Tsuru" not in by_chat[1]
    assert "**Tsuru**" in by_chat[2] and "Vocho" not in by_chat[2]
    assert result.owners_notified == 2  # type: ignore[attr-defined]


def test_owner_without_telegram_link_is_skipped_and_not_marked() -> None:
    due = FakeDue([plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15))])
    channel, logger, result = run(due, chats={})
    assert channel.sent == [] and due.marked == []
    assert result.owners_skipped == 1  # type: ignore[attr-defined]
    assert any(level == "WARNING" for level, _, _ in logger.records)


def test_deleted_vehicle_is_skipped() -> None:
    due = FakeDue([plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15))])
    channel, _, _ = run(due, vehicles=[])
    assert channel.sent == [] and due.marked == []


def test_failed_send_marks_nothing_and_other_owners_still_get_theirs() -> None:
    due = FakeDue(
        [
            plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15)),
            plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15), NEW_OWNER, OTHER_CAR),
        ]
    )
    vehicles = [vehicle(CAR, "Vocho"), vehicle(OTHER_CAR, "Tsuru", NEW_OWNER)]
    channel, logger, result = run(
        due, vehicles, chats={OWNER: 1, NEW_OWNER: 2}, channel=FakeChannel(fail_for=1)
    )
    assert [chat for chat, _ in channel.sent] == [2]
    assert [m[0].owner_id for m in due.marked] == [NEW_OWNER]
    assert result.owners_failed == 1 and result.owners_notified == 1  # type: ignore[attr-defined]
    errors = [f for level, _, f in logger.records if level == "ERROR"]
    assert errors[0]["userId"] == str(OWNER) and errors[0]["errorType"] == "RuntimeError"


def test_version_conflict_after_send_is_only_a_warning() -> None:
    oil = plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15))
    due = FakeDue([oil])
    due.conflict_on = oil
    channel, logger, result = run(due)
    assert len(channel.sent) == 1
    assert result.owners_notified == 1  # type: ignore[attr-defined]
    assert any(level == "WARNING" for level, _, _ in logger.records)


def test_logs_never_hold_chat_ids_or_message_text() -> None:
    due = FakeDue([plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15))])
    channel, logger, _ = run(due)
    logged = " ".join(f"{m} {f}" for _, m, f in logger.records)
    assert "4242" not in logged and "Vocho" not in logged
    assert "secret-ct" not in channel.sent[0][1]


def test_reminder_text_shape() -> None:
    text = reminder_text(["**Vocho**: batería vence hoy"])
    assert text.startswith("Hola") and "• **Vocho**: batería vence hoy" in text


def test_item_serviced_after_the_index_was_read_is_not_reminded() -> None:
    indexed = plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15))  # GSI1: due 12-15
    due = FakeDue([indexed])
    due.fresh[id(indexed)] = replace(
        indexed, last_done_on=date(2026, 12, 12), version=4
    )  # base table: just serviced, due in June
    channel, _, result = run(due)
    assert channel.sent == [] and due.marked == []
    assert result.owners_skipped == 1  # type: ignore[attr-defined]


def test_item_gone_from_the_base_table_is_not_reminded() -> None:
    indexed = plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15))
    due = FakeDue([indexed])
    due.fresh[id(indexed)] = None
    channel, _, _ = run(due)
    assert channel.sent == []


def test_mark_uses_the_version_from_the_base_table() -> None:
    indexed = plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 15))
    fresh = replace(indexed, version=5)
    due = FakeDue([indexed])
    due.fresh[id(indexed)] = fresh
    run(due)
    assert [m[0] for m in due.marked] == [fresh]


class ZonedClock(FakeClock):
    """Mexico City is on 2026-12-12; Cancún is already on 12-13."""

    def today(self, timezone: str = "America/Mexico_City") -> date:
        return date(2026, 12, 13) if timezone == "America/Cancun" else date(2026, 12, 12)


def test_dates_use_the_owners_timezone() -> None:
    oil = plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 13))  # due 2026-12-13
    channel, _, _ = run(FakeDue([oil]), zones={OWNER: "America/Cancun"}, clock=ZonedClock())
    assert "cambio de aceite vence hoy" in channel.sent[0][1]


def test_window_edge_is_reached_by_an_owner_ahead_of_mexico_city() -> None:
    oil = plan(MaintenanceKind.OIL_CHANGE, date(2026, 6, 28))  # due 12-28: day 16 for CDMX
    channel, _, _ = run(FakeDue([oil]), zones={OWNER: "America/Cancun"}, clock=ZonedClock())
    assert "(en 15 días)" in channel.sent[0][1]
    channel, _, _ = run(FakeDue([oil]))  # Mexico City owner: outside the window
    assert channel.sent == []
