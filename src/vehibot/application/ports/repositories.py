"""Persistence ports. Implemented in infrastructure/dynamodb (Stage 2).

Rules every implementation follows (see docs/data-model.md):
- Every read and write is scoped by `owner_id`; an item of another owner is `NotFoundError`.
- Writes fill createdAt/By, updatedAt/By, version, source and requestId from `ctx`.
- `add_*` fails with `AlreadyExistsError`; `update_*` requires `expected_version` and fails with
  `VersionConflictError` if it changed. Nothing is physically deleted.
- Sensitive fields arrive and leave as `SealedValue`; repositories never decrypt.
- Returned entities carry the stored `version`.
"""

from collections.abc import Sequence
from datetime import date
from typing import Protocol

from vehibot.application.ports.context import RequestContext
from vehibot.domain.entities.documents import InsurancePolicy, RegistrationCard
from vehibot.domain.entities.event import ServiceEvent
from vehibot.domain.entities.owner import Owner
from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.entities.vehicle import Vehicle
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.ids import UserId, VehicleId


class OwnerRepository(Protocol):
    def get(self, owner_id: UserId) -> Owner | None: ...

    def find_by_telegram_id(self, telegram_id: int) -> Owner | None:
        """Resolve the channel identity. The Telegram id is never logged or stored elsewhere."""
        ...

    def add(self, owner: Owner, telegram_id: int, ctx: RequestContext) -> Owner:
        """Create the profile, its channel identity and the reverse Telegram link in one
        transaction."""
        ...

    def update(self, owner: Owner, expected_version: int, ctx: RequestContext) -> Owner: ...

    def telegram_chat_for(self, owner_id: UserId) -> int | None:
        """The Telegram chat to message the owner unprompted (reminders); None if unlinked.

        The value is never logged or written to audit fields.
        """
        ...

    def link_telegram(self, owner_id: UserId, telegram_id: int, ctx: RequestContext) -> None:
        """Write the reverse Telegram link if it is missing (owners registered before it
        existed). Idempotent; never overwrites an existing link."""
        ...


class VehicleRepository(Protocol):
    def get(self, owner_id: UserId, vehicle_id: VehicleId) -> Vehicle | None: ...

    def list_for_owner(self, owner_id: UserId) -> Sequence[Vehicle]: ...

    def add(self, vehicle: Vehicle, ctx: RequestContext) -> Vehicle: ...

    def update(self, vehicle: Vehicle, expected_version: int, ctx: RequestContext) -> Vehicle: ...

    def soft_delete(
        self, owner_id: UserId, vehicle_id: VehicleId, expected_version: int, ctx: RequestContext
    ) -> None: ...


class DocumentRepository(Protocol):
    """Insurance policy and registration card: at most one of each per vehicle."""

    def get_policy(self, owner_id: UserId, vehicle_id: VehicleId) -> InsurancePolicy | None: ...

    def save_policy(
        self, policy: InsurancePolicy, expected_version: int | None, ctx: RequestContext
    ) -> InsurancePolicy:
        """`expected_version=None` creates it; otherwise replaces the current one."""
        ...

    def get_registration(
        self, owner_id: UserId, vehicle_id: VehicleId
    ) -> RegistrationCard | None: ...

    def save_registration(
        self, card: RegistrationCard, expected_version: int | None, ctx: RequestContext
    ) -> RegistrationCard: ...


class EventRepository(Protocol):
    def add(self, event: ServiceEvent, ctx: RequestContext) -> ServiceEvent: ...

    def list_for_vehicle(
        self, owner_id: UserId, vehicle_id: VehicleId, limit: int = 20
    ) -> Sequence[ServiceEvent]:
        """Newest first."""
        ...


class PlanRepository(Protocol):
    def get(
        self, owner_id: UserId, vehicle_id: VehicleId, kind: MaintenanceKind
    ) -> MaintenancePlan | None: ...

    def list_for_vehicle(
        self, owner_id: UserId, vehicle_id: VehicleId
    ) -> Sequence[MaintenancePlan]: ...

    def save(
        self, plan: MaintenancePlan, expected_version: int | None, ctx: RequestContext
    ) -> MaintenancePlan:
        """Creates or updates the plan and keeps GSI1 (due date) in step with it."""
        ...


DueItem = MaintenancePlan | InsurancePolicy | RegistrationCard


class DueItemsQuery(Protocol):
    """The one cross-owner read: sparse GSI1, used only by the reminders function."""

    def due_between(self, start: date, end: date) -> Sequence[MaintenancePlan]: ...

    def documents_due_between(
        self, start: date, end: date
    ) -> Sequence[InsurancePolicy | RegistrationCard]: ...

    def current(self, item: DueItem) -> DueItem | None:
        """The item as stored now (consistent read of the base table), or None if it is gone.

        GSI1 is eventually consistent: re-read before acting on what the index returned.
        """
        ...

    def mark_notified(self, item: DueItem, on: date, ctx: RequestContext) -> None:
        """Set only `lastNotifiedOn` (`ultimo_aviso`), with the item's version as read.

        Raises `VersionConflictError` if it changed meanwhile and `NotFoundError` if it is gone.
        """
        ...
