"""Maintenance and due-date rules. Pure functions: `today` is always passed in, never read."""

import calendar
from dataclasses import dataclass, replace
from datetime import date, timedelta

from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.errors import DomainError
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.interval import MaintenanceInterval
from vehibot.domain.value_objects.measures import Kilometers

REMINDER_WINDOW_DAYS = 15
RESEND_AFTER_DAYS = 7
KM_WARNING_THRESHOLD = 1_000

DEFAULT_INTERVALS: dict[MaintenanceKind, MaintenanceInterval] = {
    MaintenanceKind.OIL_CHANGE: MaintenanceInterval(km=Kilometers(10_000), months=6),
    MaintenanceKind.MAJOR_SERVICE: MaintenanceInterval(km=Kilometers(40_000), months=24),
    MaintenanceKind.TIRE_ROTATION: MaintenanceInterval(km=Kilometers(10_000)),
    MaintenanceKind.TIRE_REPLACEMENT: MaintenanceInterval(km=Kilometers(50_000), months=60),
    MaintenanceKind.BATTERY: MaintenanceInterval(months=36),
}


@dataclass(frozen=True, slots=True)
class DuePoint:
    """When a plan is next due. Either part is None when it can't be computed."""

    on: date | None
    km: int | None  # plain int: a computed due point may pass the odometer cap


def add_months(start: date, months: int) -> date:
    """Same day `months` later, clamped to the last day of a shorter month (Jan 31 + 1 = Feb 28)."""
    month_index = start.month - 1 + months
    year, month = start.year + month_index // 12, month_index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def next_due(plan: MaintenancePlan) -> DuePoint:
    interval = plan.interval
    on = (
        add_months(plan.last_done_on, interval.months)
        if plan.last_done_on is not None and interval.months is not None
        else None
    )
    km = (
        plan.last_done_km.value + interval.km.value
        if plan.last_done_km is not None and interval.km is not None
        else None
    )
    return DuePoint(on=on, km=km)


def km_remaining(plan: MaintenancePlan, odometer: Kilometers) -> int | None:
    """Km left until the plan is due; negative when overdue; None without a km baseline."""
    due_km = next_due(plan).km
    return None if due_km is None else due_km - odometer.value


def needs_km_warning(plan: MaintenancePlan, odometer: Kilometers) -> bool:
    """On an odometer update: warn when fewer than 1,000 km remain (or it's already overdue)."""
    remaining = km_remaining(plan, odometer)
    return remaining is not None and remaining < KM_WARNING_THRESHOLD


def due_within(due_on: date | None, today: date, days: int = REMINDER_WINDOW_DAYS) -> bool:
    """True when the date falls in the next `days` days, or has already passed."""
    return due_on is not None and due_on <= today + timedelta(days=days)


def is_due(plan: MaintenancePlan, today: date, odometer: Kilometers) -> bool:
    """Due at whichever comes first: the date or the km."""
    point = next_due(plan)
    by_date = point.on is not None and point.on <= today
    by_km = point.km is not None and odometer.value >= point.km
    return by_date or by_km


def should_notify(last_notified_on: date | None, today: date) -> bool:
    """Reminders are not resent within 7 days (`ultimo_aviso`)."""
    return last_notified_on is None or (today - last_notified_on).days >= RESEND_AFTER_DAYS


def needs_reminder(plan: MaintenancePlan, today: date) -> bool:
    """Daily reminder check (date only): due within 15 days or overdue, not notified this week.

    The reminders function only sees GSI1 items, never odometers. The km side is checked
    with `needs_km_warning` when the user updates the odometer.
    """
    return due_within(next_due(plan).on, today) and should_notify(plan.last_notified_on, today)


def mark_done(plan: MaintenancePlan, done_on: date, odometer: Kilometers | None) -> MaintenancePlan:
    """Logging the matching service event resets the plan (and clears the last reminder).

    Plans with a km interval need the km at the service; when the event has none, the use case
    passes the vehicle's current odometer, so the km baseline is never lost.
    """
    if odometer is None and plan.interval.km is not None:
        raise DomainError("This maintenance needs the odometer reading at the service")
    if plan.last_done_on is not None and done_on < plan.last_done_on:
        raise DomainError("A plan can't be reset to an earlier date than its last service")
    return replace(plan, last_done_on=done_on, last_done_km=odometer, last_notified_on=None)


def mark_notified(plan: MaintenancePlan, today: date) -> MaintenancePlan:
    return replace(plan, last_notified_on=today)
