"""Daily reminders: message each owner about what is due in the next 15 days, or overdue.

Runs from EventBridge Scheduler with no user in the loop (source = scheduler). It reads only
the sparse due-date index, the vehicle (for its alias) and the owner's Telegram link, and never
decrypts: the message names vehicles by alias, never by plate.

GSI1 is eventually consistent, so every candidate is re-read from the base table before it
is listed: a service logged just before the run is never reminded, and the version used to
mark it is the current one.

Each owner gets one message. Items are marked notified (`ultimo_aviso`) only after it was sent,
so a failed send is retried the next day instead of being silenced for a week.
"""

import time
import traceback
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from vehibot.application.errors import NotFoundError, VersionConflictError
from vehibot.application.formatting import KIND_LABELS, format_date
from vehibot.application.ports.context import RequestContext
from vehibot.application.ports.conversation import ChatChannel
from vehibot.application.ports.repositories import (
    DueItem,
    DueItemsQuery,
    OwnerRepository,
    VehicleRepository,
)
from vehibot.application.ports.system import AppLogger, Clock
from vehibot.domain.entities.documents import InsurancePolicy
from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.services.maintenance import (
    REMINDER_WINDOW_DAYS,
    due_within,
    needs_reminder,
    next_due,
    should_notify,
)
from vehibot.domain.value_objects.ids import UserId

ACTION = "reminders"
GREETING = "Hola, te recuerdo lo que tienes pendiente:"
CLOSING = "Cuando lo resuelvas, avísame y lo registro."


@dataclass(frozen=True, slots=True)
class ReminderRun:
    owners_notified: int = 0
    items_notified: int = 0
    owners_skipped: int = 0  # no Telegram link yet, or every vehicle gone
    owners_failed: int = 0


@dataclass(frozen=True, slots=True)
class _Line:
    due_on: date
    text: str
    item: DueItem


def _due_on(item: DueItem) -> date | None:
    return next_due(item).on if isinstance(item, MaintenancePlan) else item.due_on


def _label(item: DueItem) -> str:
    if isinstance(item, MaintenancePlan):
        return KIND_LABELS[item.kind]
    return "póliza de seguro" if isinstance(item, InsurancePolicy) else "tarjeta de circulación"


def _when(due_on: date, today: date) -> str:
    days = (due_on - today).days
    if days == 0:
        return "vence hoy"
    if days == 1:
        return "vence mañana"
    if days > 1:
        return f"vence el {format_date(due_on)} (en {days} días)"
    overdue = "hace 1 día" if days == -1 else f"hace {-days} días"
    return f"venció el {format_date(due_on)} ({overdue})"


def _wanted(item: DueItem, today: date) -> bool:
    """Due within the window or overdue, and not reminded in the last 7 days."""
    if isinstance(item, MaintenancePlan):
        return needs_reminder(item, today)
    return due_within(item.due_on, today) and should_notify(item.last_notified_on, today)


def reminder_text(lines: Sequence[str]) -> str:
    bullets = "\n".join(f"• {line}" for line in lines)
    return f"{GREETING}\n\n{bullets}\n\n{CLOSING}"


class SendReminders:
    def __init__(
        self,
        due: DueItemsQuery,
        vehicles: VehicleRepository,
        owners: OwnerRepository,
        channel: ChatChannel,
        clock: Clock,
        logger: AppLogger,
    ) -> None:
        self._due = due
        self._vehicles = vehicles
        self._owners = owners
        self._channel = channel
        self._clock = clock
        self._logger = logger

    def __call__(self, ctx: RequestContext) -> ReminderRun:
        started = time.monotonic()
        today = self._clock.today()
        by_owner = self._pending(today)
        run = ReminderRun()
        for owner_id, items in by_owner.items():
            owner_ctx = replace(ctx, actor=None)  # automated write: updatedBy = scheduler
            try:
                sent = self._notify(owner_id, items, today, owner_ctx)
            except Exception as exc:
                run = replace(run, owners_failed=run.owners_failed + 1)
                self._logger.error(
                    "reminder failed",
                    action=ACTION,
                    userId=str(owner_id),
                    source=ctx.source.value,
                    requestId=ctx.request_id,
                    errorType=type(exc).__name__,
                    stack=traceback.format_exc(),
                )
                continue
            if sent == 0:
                run = replace(run, owners_skipped=run.owners_skipped + 1)
            else:
                run = replace(
                    run,
                    owners_notified=run.owners_notified + 1,
                    items_notified=run.items_notified + sent,
                )
        self._logger.info(
            "reminders run finished",
            action=ACTION,
            source=ctx.source.value,
            requestId=ctx.request_id,
            ownersNotified=run.owners_notified,
            itemsNotified=run.items_notified,
            ownersSkipped=run.owners_skipped,
            ownersFailed=run.owners_failed,
            durationMs=round((time.monotonic() - started) * 1000),
        )
        return run

    def _pending(self, today: date) -> dict[UserId, list[DueItem]]:
        """Candidates: due within the window or overdue (no lower bound), not notified this
        week. Checked against a day later than the run's date, so owners in a timezone ahead of
        it aren't missed; `_notify` decides exactly on the owner's own date."""
        today = today + timedelta(days=1)
        end = today + timedelta(days=REMINDER_WINDOW_DAYS)
        items: list[DueItem] = [p for p in self._due.due_between(date.min, end)]
        items += self._due.documents_due_between(date.min, end)
        by_owner: dict[UserId, list[DueItem]] = defaultdict(list)
        for item in items:
            if _wanted(item, today):
                by_owner[item.owner_id].append(item)
        return by_owner

    def _notify(
        self, owner_id: UserId, items: Sequence[DueItem], today: date, ctx: RequestContext
    ) -> int:
        """Send one message to the owner, then mark what it listed. Returns items sent.

        Day counts and the 15-day and 7-day rules use the date in the owner's timezone.
        """
        owner = self._owners.get(owner_id)
        if owner is not None:
            today = self._clock.today(owner.timezone)
        chat_id = self._owners.telegram_chat_for(owner_id)
        if chat_id is None:
            self._logger.warning(
                "reminder skipped: owner has no Telegram link yet",
                action=ACTION,
                userId=str(owner_id),
                source=ctx.source.value,
                requestId=ctx.request_id,
            )
            return 0
        aliases: dict[str, str | None] = {}
        lines: list[_Line] = []
        for indexed in items:
            item = self._due.current(indexed)
            if item is None or not _wanted(item, today):
                continue  # changed since the index was read (serviced, renewed or reminded)
            key = str(item.vehicle_id)
            if key not in aliases:
                vehicle = self._vehicles.get(owner_id, item.vehicle_id)
                aliases[key] = vehicle.alias if vehicle is not None else None
            alias, due_on = aliases[key], _due_on(item)
            if alias is None or due_on is None:
                continue  # vehicle deleted meanwhile; nothing to remind
            lines.append(_Line(due_on, f"**{alias}**: {_label(item)} {_when(due_on, today)}", item))
        if not lines:
            return 0
        lines.sort(key=lambda line: line.due_on)
        self._channel.send_text(chat_id, reminder_text([line.text for line in lines]))
        for line in lines:
            try:
                self._due.mark_notified(line.item, today, ctx)
            except (VersionConflictError, NotFoundError) as exc:
                # Changed by the owner since it was read (for example, just serviced).
                self._logger.warning(
                    "reminder sent but not marked",
                    action=ACTION,
                    userId=str(owner_id),
                    source=ctx.source.value,
                    requestId=ctx.request_id,
                    errorType=type(exc).__name__,
                )
        self._logger.info(
            "reminder sent",
            action=ACTION,
            userId=str(owner_id),
            source=ctx.source.value,
            requestId=ctx.request_id,
            items=len(lines),
        )
        return len(lines)
