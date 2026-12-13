from datetime import date

import pytest

from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.errors import DomainError
from vehibot.domain.services import maintenance as m
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.ids import UserId, VehicleId
from vehibot.domain.value_objects.interval import MaintenanceInterval
from vehibot.domain.value_objects.measures import Kilometers

OWNER = UserId("01JF0000000000000000000001")
VEH = VehicleId("01JF0000000000000000000002")
TODAY = date(2026, 12, 12)


def oil_plan(**overrides: object) -> MaintenancePlan:
    fields: dict[str, object] = {
        "owner_id": OWNER,
        "vehicle_id": VEH,
        "kind": MaintenanceKind.OIL_CHANGE,
        "interval": m.DEFAULT_INTERVALS[MaintenanceKind.OIL_CHANGE],
        "last_done_on": date(2026, 7, 1),
        "last_done_km": Kilometers(40_000),
    }
    fields.update(overrides)
    return MaintenancePlan(**fields)  # type: ignore[arg-type]


def test_defaults_match_the_rules() -> None:
    d = m.DEFAULT_INTERVALS
    assert d[MaintenanceKind.OIL_CHANGE] == MaintenanceInterval(Kilometers(10_000), 6)
    assert d[MaintenanceKind.MAJOR_SERVICE] == MaintenanceInterval(Kilometers(40_000), 24)
    assert d[MaintenanceKind.TIRE_ROTATION] == MaintenanceInterval(km=Kilometers(10_000))
    assert d[MaintenanceKind.TIRE_REPLACEMENT] == MaintenanceInterval(Kilometers(50_000), 60)
    assert d[MaintenanceKind.BATTERY] == MaintenanceInterval(months=36)
    assert set(d) == set(MaintenanceKind)


@pytest.mark.parametrize(
    ("start", "months", "expected"),
    [
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2028, 1, 31), 1, date(2028, 2, 29)),
        (date(2026, 7, 15), 6, date(2027, 1, 15)),
        (date(2026, 12, 1), 24, date(2028, 12, 1)),
    ],
)
def test_add_months(start: date, months: int, expected: date) -> None:
    assert m.add_months(start, months) == expected


def test_next_due_has_date_and_km() -> None:
    assert m.next_due(oil_plan()) == m.DuePoint(on=date(2027, 1, 1), km=50_000)


def test_next_due_without_baseline_is_unknown() -> None:
    point = m.next_due(oil_plan(last_done_on=None, last_done_km=None))
    assert point == m.DuePoint(on=None, km=None)


class TestWhicheverComesFirst:
    def test_due_by_km_before_date(self) -> None:
        assert m.is_due(oil_plan(), TODAY, Kilometers(50_000))

    def test_due_by_date_before_km(self) -> None:
        assert m.is_due(oil_plan(), date(2027, 1, 1), Kilometers(41_000))

    def test_not_due_yet(self) -> None:
        assert not m.is_due(oil_plan(), TODAY, Kilometers(49_999))


class TestKmWarning:
    def test_warns_under_1000_km(self) -> None:
        assert m.km_remaining(oil_plan(), Kilometers(49_001)) == 999
        assert m.needs_km_warning(oil_plan(), Kilometers(49_001))

    def test_no_warning_at_exactly_1000_km(self) -> None:
        assert not m.needs_km_warning(oil_plan(), Kilometers(49_000))

    def test_overdue_still_warns(self) -> None:
        assert m.km_remaining(oil_plan(), Kilometers(51_000)) == -1_000
        assert m.needs_km_warning(oil_plan(), Kilometers(51_000))

    def test_date_only_plan_never_warns_by_km(self) -> None:
        battery = oil_plan(kind=MaintenanceKind.BATTERY, interval=MaintenanceInterval(months=36))
        assert m.km_remaining(battery, Kilometers(1_000_000)) is None
        assert not m.needs_km_warning(battery, Kilometers(1_000_000))


class TestReminderWindow:
    def test_due_within_15_days_inclusive(self) -> None:
        assert m.due_within(date(2026, 12, 27), TODAY)
        assert not m.due_within(date(2026, 12, 28), TODAY)

    def test_overdue_counts_as_due(self) -> None:
        assert m.due_within(date(2026, 1, 1), TODAY)

    def test_no_date_is_never_within(self) -> None:
        assert not m.due_within(None, TODAY)

    @pytest.mark.parametrize(
        ("last", "expected"),
        [(None, True), (date(2026, 12, 6), False), (date(2026, 12, 5), True)],
    )
    def test_not_resent_within_7_days(self, last: date | None, expected: bool) -> None:
        assert m.should_notify(last, TODAY) is expected

    def test_needs_reminder_combines_window_and_resend(self) -> None:
        soon = oil_plan(last_done_on=date(2026, 6, 20))  # due 2026-12-20
        assert m.needs_reminder(soon, TODAY)
        notified = m.mark_notified(soon, date(2026, 12, 10))
        assert not m.needs_reminder(notified, TODAY)
        assert not m.needs_reminder(oil_plan(), TODAY)

    def test_overdue_keeps_reminding_every_7_days(self) -> None:
        overdue = m.mark_notified(oil_plan(last_done_on=date(2026, 5, 1)), date(2026, 12, 5))
        assert m.needs_reminder(overdue, TODAY)

    def test_km_only_plan_is_not_a_daily_reminder(self) -> None:
        rotation = oil_plan(interval=MaintenanceInterval(km=Kilometers(10_000)))
        assert not m.needs_reminder(rotation, TODAY)


class TestMarkDone:
    def test_resets_baseline_and_last_notice(self) -> None:
        plan = m.mark_notified(oil_plan(), date(2026, 12, 1))
        done = m.mark_done(plan, TODAY, Kilometers(49_500))
        assert done.last_done_on == TODAY
        assert done.last_done_km == Kilometers(49_500)
        assert done.last_notified_on is None
        assert m.next_due(done) == m.DuePoint(on=date(2027, 6, 12), km=59_500)

    def test_km_plan_needs_the_odometer(self) -> None:
        with pytest.raises(DomainError):
            m.mark_done(oil_plan(), TODAY, None)
        battery = oil_plan(interval=MaintenanceInterval(months=36), last_done_km=None)
        assert m.mark_done(battery, TODAY, None).last_done_on == TODAY

    def test_due_point_near_the_odometer_cap(self) -> None:
        plan = oil_plan(last_done_km=Kilometers(1_995_000))
        assert m.next_due(plan).km == 2_005_000
        assert m.km_remaining(plan, Kilometers(2_000_000)) == 5_000

    def test_cannot_go_back_in_time(self) -> None:
        with pytest.raises(DomainError):
            m.mark_done(oil_plan(), date(2026, 6, 30), Kilometers(39_000))
