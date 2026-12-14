"""Use cases behind the chat tools. Each handler gets a typed command (already validated) and
the ToolCallContext; the owner always comes from that context.

Results are what the model reads: Spanish keys, dates and km already formatted, and
placeholders instead of sensitive values. Nothing here decrypts.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta

from vehibot.application.formatting import format_date, format_km
from vehibot.application.ports.repositories import (
    DocumentRepository,
    EventRepository,
    OwnerRepository,
    PlanRepository,
    VehicleRepository,
)
from vehibot.application.ports.security import FieldCipher
from vehibot.application.ports.system import Clock, IdGenerator
from vehibot.application.tools.base import Handler, ToolCallContext, ToolOutcome
from vehibot.application.tools.catalog import (
    GetDocuments,
    GetHistory,
    GetPending,
    GetVehicle,
    ListVehicles,
    LogService,
    RegisterOwner,
    RegisterVehicle,
    SavePolicy,
    SaveRegistration,
    SetPlan,
    UpdateOdometer,
)
from vehibot.domain.entities.documents import InsurancePolicy, RegistrationCard
from vehibot.domain.entities.event import ServiceEvent
from vehibot.domain.entities.owner import Owner
from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.entities.vehicle import Vehicle, alias_key
from vehibot.domain.services.maintenance import (
    DEFAULT_INTERVALS,
    KM_WARNING_THRESHOLD,
    REMINDER_WINDOW_DAYS,
    due_within,
    km_remaining,
    mark_done,
    needs_km_warning,
    next_due,
)
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.ids import EventId, UserId, VehicleId
from vehibot.domain.value_objects.measures import Kilometers
from vehibot.domain.value_objects.sensitive import SealedValue, SensitiveField

KIND_LABELS: dict[MaintenanceKind, str] = {
    MaintenanceKind.OIL_CHANGE: "cambio de aceite",
    MaintenanceKind.MAJOR_SERVICE: "servicio mayor",
    MaintenanceKind.TIRE_ROTATION: "rotación de llantas",
    MaintenanceKind.TIRE_REPLACEMENT: "cambio de llantas",
    MaintenanceKind.BATTERY: "batería",
}
PENDING_SCOPE = "mantenimientos, póliza de seguro y tarjeta de circulación"
NOT_TRACKED = "verificación, tenencia, multas: VehiBot no las registra; no hay datos de ellas"
NO_VEHICLES = "El usuario no tiene vehículos registrados. Ofrece registrar uno."
EVENT_SCAN_LIMIT = 500  # per vehicle; enough to find the latest service of a kind


class _VehicleNotFoundError(Exception):
    def __init__(self, aliases: list[str]) -> None:
        self.aliases = aliases


def _not_found(exc: _VehicleNotFoundError) -> ToolOutcome:
    if not exc.aliases:
        return ToolOutcome.error(NO_VEHICLES)
    return ToolOutcome.error(
        "No hay un vehículo con ese alias. Sus vehículos: " + ", ".join(exc.aliases)
    )


def _owner(call: ToolCallContext) -> UserId:
    # ToolRegistry refuses owner-only tools without an owner; this keeps mypy and us honest.
    if call.owner_id is None:
        raise PermissionError("owner required")
    return call.owner_id


def _known_odometer(vehicle: Vehicle) -> Kilometers | None:
    """The stored odometer, or None when the user never gave one (stored as 0, no date)."""
    if vehicle.odometer_updated_on is None and vehicle.odometer.value == 0:
        return None
    return vehicle.odometer


def _plan_summary(plan: MaintenancePlan) -> dict[str, object]:
    point = next_due(plan)
    every = []
    if plan.interval.km is not None:
        every.append(format_km(plan.interval.km.value))
    if plan.interval.months is not None:
        every.append(f"{plan.interval.months} meses")
    return {
        "tipo": KIND_LABELS[plan.kind],
        "cada": " o ".join(every),
        "proxima_fecha": format_date(point.on) if point.on else None,
        "proximo_km": format_km(point.km) if point.km is not None else None,
    }


class ChatTools:
    def __init__(
        self,
        owners: OwnerRepository,
        vehicles: VehicleRepository,
        documents: DocumentRepository,
        events: EventRepository,
        plans: PlanRepository,
        cipher: FieldCipher,
        ids: IdGenerator,
        clock: Clock,
    ) -> None:
        self._owners = owners
        self._vehicles = vehicles
        self._documents = documents
        self._events = events
        self._plans = plans
        self._cipher = cipher
        self._ids = ids
        self._clock = clock

    def handlers(self) -> Mapping[str, Handler]:
        return {
            "registrar_usuario": self.register_owner,
            "listar_vehiculos": self.list_vehicles,
            "registrar_vehiculo": self.register_vehicle,
            "consultar_vehiculo": self.get_vehicle,
            "actualizar_kilometraje": self.update_odometer,
            "guardar_poliza": self.save_policy,
            "guardar_tarjeta_circulacion": self.save_registration,
            "consultar_documentos": self.get_documents,
            "registrar_servicio": self.log_service,
            "consultar_historial": self.get_history,
            "consultar_pendientes": self.get_pending,
            "configurar_mantenimiento": self.set_plan,
        }

    # --- helpers -------------------------------------------------------------------------

    def _today(self) -> date:
        return self._clock.today()

    def _find(self, owner_id: UserId, alias: str) -> Vehicle:
        vehicles = self._vehicles.list_for_owner(owner_id)
        key = alias_key(alias)
        for vehicle in vehicles:
            if vehicle.alias_key == key:
                return vehicle
        raise _VehicleNotFoundError([v.alias for v in vehicles])

    def _seal(self, plain: str, field: SensitiveField, owner_id: UserId) -> SealedValue:
        return self._cipher.seal(plain, field, owner_id)

    def _placeholder(self, sealed: SealedValue | None, call: ToolCallContext) -> str | None:
        return None if sealed is None else call.vault.hold(sealed, _owner(call))

    # --- owner ---------------------------------------------------------------------------

    def register_owner(self, cmd: RegisterOwner, call: ToolCallContext) -> ToolOutcome:
        if call.owner_id is not None:
            owner = self._owners.get(call.owner_id)
            name = owner.display_name if owner else cmd.display_name
            return ToolOutcome.ok(ya_registrado=True, nombre=name)
        if call.telegram_id is None:
            return ToolOutcome.error("El registro se hace desde Telegram.")
        existing = self._owners.find_by_telegram_id(call.telegram_id)
        if existing is not None:
            return ToolOutcome(
                {"ya_registrado": True, "nombre": existing.display_name},
                registered_owner=existing.user_id,
            )
        owner = Owner(user_id=UserId(self._ids.new_ulid()), display_name=cmd.display_name)
        saved = self._owners.add(owner, call.telegram_id, call.request)
        return ToolOutcome(
            {"registrado": True, "nombre": saved.display_name}, registered_owner=saved.user_id
        )

    # --- vehicles ------------------------------------------------------------------------

    def list_vehicles(self, cmd: ListVehicles, call: ToolCallContext) -> ToolOutcome:
        vehicles = self._vehicles.list_for_owner(_owner(call))
        if not vehicles:
            return ToolOutcome.ok(vehiculos=[], nota=NO_VEHICLES)
        return ToolOutcome.ok(
            vehiculos=[
                {"alias": v.alias, "marca": v.make, "modelo": v.model, "anio": v.year}
                for v in vehicles
            ]
        )

    def register_vehicle(self, cmd: RegisterVehicle, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        try:
            self._find(owner_id, cmd.alias)
            return ToolOutcome.error("Ya hay un vehículo con ese alias. Pide otro alias.")
        except _VehicleNotFoundError:
            pass
        today = self._today()
        vehicle = Vehicle(
            vehicle_id=VehicleId(self._ids.new_ulid()),
            owner_id=owner_id,
            alias=cmd.alias,
            make=cmd.make,
            model=cmd.model,
            year=cmd.year,
            odometer=cmd.odometer or Kilometers(0),
            odometer_updated_on=today if cmd.odometer else None,
            plate=self._seal(cmd.plate.reveal(), SensitiveField.PLATE, owner_id)
            if cmd.plate
            else None,
            vin=self._seal(cmd.vin.reveal(), SensitiveField.VIN, owner_id) if cmd.vin else None,
            vin_last4=cmd.vin.last4 if cmd.vin else None,
        )
        saved = self._vehicles.add(vehicle, call.request)
        # Suggested plans, counted from today, so reminders work from day one.
        for kind, interval in DEFAULT_INTERVALS.items():
            plan = MaintenancePlan(
                owner_id=owner_id,
                vehicle_id=saved.vehicle_id,
                kind=kind,
                interval=interval,
                last_done_on=today,
                last_done_km=cmd.odometer,
            )
            self._plans.save(plan, None, call.request)
        return ToolOutcome.ok(
            registrado=True,
            alias=saved.alias,
            placa_guardada=cmd.plate is not None,
            vin_guardado=cmd.vin is not None,
            mantenimientos_programados=[KIND_LABELS[k] for k in DEFAULT_INTERVALS],
            nota=(
                "Los mantenimientos se calculan desde hoy con intervalos sugeridos. Si el "
                "usuario dice cuándo fue el último servicio, regístralo con registrar_servicio."
            ),
        )

    def get_vehicle(self, cmd: GetVehicle, call: ToolCallContext) -> ToolOutcome:
        try:
            v = self._find(_owner(call), cmd.alias)
        except _VehicleNotFoundError as exc:
            return _not_found(exc)
        wanted = cmd.fields
        data: dict[str, object] = {"alias": v.alias}

        def want(field: str) -> bool:
            return wanted is None or field in wanted

        if want("marca"):
            data["marca"] = v.make
        if want("modelo"):
            data["modelo"] = v.model
        if want("anio"):
            data["anio"] = v.year
        if want("kilometraje"):
            known = _known_odometer(v)
            data["kilometraje"] = format_km(known.value) if known else "no registrado"
            if v.odometer_updated_on:
                data["kilometraje_al"] = format_date(v.odometer_updated_on)
        # A marker is held only for a sensitive field that was asked for, so nothing else
        # can be revealed in the reply.
        if want("placa"):
            data["placa"] = self._placeholder(v.plate, call) or "no registrada"
        if want("vin"):
            data["vin"] = self._placeholder(v.vin, call) or "no registrado"
        return ToolOutcome.ok(**data)

    def update_odometer(self, cmd: UpdateOdometer, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        try:
            v = self._find(owner_id, cmd.alias)
        except _VehicleNotFoundError as exc:
            return _not_found(exc)
        updated = v.with_odometer(cmd.odometer, self._today())  # DomainError if backwards
        self._vehicles.update(updated, v.version, call.request)
        warnings = []
        for plan in self._plans.list_for_vehicle(owner_id, v.vehicle_id):
            if needs_km_warning(plan, cmd.odometer):
                remaining = km_remaining(plan, cmd.odometer) or 0
                warnings.append(
                    {
                        "tipo": KIND_LABELS[plan.kind],
                        "km_restantes": remaining,
                        "vencido": remaining <= 0,
                    }
                )
        return ToolOutcome.ok(
            guardado=True, kilometraje=format_km(cmd.odometer.value), avisos=warnings
        )

    # --- documents -----------------------------------------------------------------------

    def save_policy(self, cmd: SavePolicy, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        try:
            v = self._find(owner_id, cmd.alias)
        except _VehicleNotFoundError as exc:
            return _not_found(exc)
        current = self._documents.get_policy(owner_id, v.vehicle_id)
        # The domain needs a start date; without one, store a one-year term internally.
        # It is never shown to the user (get_documents omits "inicio").
        starts_on = cmd.starts_on or (cmd.expires_on - timedelta(days=365))
        policy = InsurancePolicy(
            owner_id=owner_id,
            vehicle_id=v.vehicle_id,
            insurer=cmd.insurer,
            number=self._seal(cmd.number.reveal(), SensitiveField.POLICY_NUMBER, owner_id),
            starts_on=starts_on,
            expires_on=cmd.expires_on,
            version=current.version if current else 0,
        )
        self._documents.save_policy(policy, current.version if current else None, call.request)
        return ToolOutcome.ok(
            guardada=True,
            reemplazo_anterior=current is not None,
            aseguradora=policy.insurer,
            vence=format_date(policy.expires_on),
            dias_restantes=(policy.expires_on - self._today()).days,
        )

    def save_registration(self, cmd: SaveRegistration, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        try:
            v = self._find(owner_id, cmd.alias)
        except _VehicleNotFoundError as exc:
            return _not_found(exc)
        current = self._documents.get_registration(owner_id, v.vehicle_id)
        card = RegistrationCard(
            owner_id=owner_id,
            vehicle_id=v.vehicle_id,
            number=self._seal(cmd.number.reveal(), SensitiveField.REGISTRATION_NUMBER, owner_id),
            issued_on=cmd.issued_on,
            expires_on=cmd.expires_on,
            version=current.version if current else 0,
        )
        self._documents.save_registration(card, current.version if current else None, call.request)
        return ToolOutcome.ok(
            guardada=True,
            reemplazo_anterior=current is not None,
            vence=format_date(card.expires_on) if card.expires_on else "sin vencimiento",
            dias_restantes=(card.expires_on - self._today()).days if card.expires_on else None,
        )

    def get_documents(self, cmd: GetDocuments, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        try:
            v = self._find(owner_id, cmd.alias)
        except _VehicleNotFoundError as exc:
            return _not_found(exc)
        today = self._today()
        policy = self._documents.get_policy(owner_id, v.vehicle_id)
        card = self._documents.get_registration(owner_id, v.vehicle_id)
        return ToolOutcome.ok(
            alias=v.alias,
            poliza=None
            if policy is None
            else {
                "aseguradora": policy.insurer,
                "numero": self._placeholder(policy.number, call),
                "vence": format_date(policy.expires_on),
                "dias_restantes": (policy.expires_on - today).days,
                "vencida": policy.expires_on < today,
            },
            tarjeta_circulacion=None
            if card is None
            else {
                "numero": self._placeholder(card.number, call),
                "expedida": format_date(card.issued_on) if card.issued_on else None,
                "vence": format_date(card.expires_on) if card.expires_on else "sin vencimiento",
                "dias_restantes": (card.expires_on - today).days if card.expires_on else None,
                "vencida": card.expires_on is not None and card.expires_on < today,
            },
        )

    # --- service events and plans --------------------------------------------------------

    def log_service(self, cmd: LogService, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        try:
            v = self._find(owner_id, cmd.alias)
        except _VehicleNotFoundError as exc:
            return _not_found(exc)
        today = self._today()
        if cmd.occurred_on > today:
            return ToolOutcome.error("La fecha del servicio no puede ser futura.")
        plan = None
        service_km = cmd.odometer
        if cmd.kind is not None:
            plan = self._plans.get(owner_id, v.vehicle_id, cmd.kind) or MaintenancePlan(
                owner_id=owner_id,
                vehicle_id=v.vehicle_id,
                kind=cmd.kind,
                interval=DEFAULT_INTERVALS[cmd.kind],
            )
            # The stored odometer only describes a service done today.
            service_km = cmd.odometer or (_known_odometer(v) if cmd.occurred_on == today else None)
            if plan.interval.km is not None and service_km is None:
                return ToolOutcome.error(
                    "Para este mantenimiento necesito el kilometraje al hacer el servicio."
                )
            latest = next(
                (
                    e.occurred_on
                    for e in self._events.list_for_vehicle(owner_id, v.vehicle_id, EVENT_SCAN_LIMIT)
                    if e.kind is cmd.kind
                ),
                None,
            )
            if latest is not None and cmd.occurred_on < latest:
                plan = None  # an older service: keep it in history, don't move the plan back
            elif plan.last_done_on is not None and cmd.occurred_on < plan.last_done_on:
                # The plan's start is the registration date, not a real service: replace it.
                plan = replace(plan, last_done_on=None, last_done_km=None)
        event = ServiceEvent(
            event_id=EventId(self._ids.new_ulid()),
            owner_id=owner_id,
            vehicle_id=v.vehicle_id,
            occurred_on=cmd.occurred_on,
            description=cmd.description,
            kind=cmd.kind,
            odometer=cmd.odometer,
            cost=cmd.cost,
        )
        # Plan first: if it conflicts, nothing else is written and a retry is safe. (One
        # transaction for event + plan is the proper fix; see the ports review on #7.)
        result: dict[str, object] = {"registrado": True}
        if plan is not None:
            reset = mark_done(plan, cmd.occurred_on, service_km)
            expected = plan.version if self._plans.get(owner_id, v.vehicle_id, plan.kind) else None
            self._plans.save(reset, expected, call.request)
            result["plan_reiniciado"] = _plan_summary(reset)
        self._events.add(event, call.request)
        if cmd.odometer is not None and cmd.odometer > v.odometer:
            self._vehicles.update(v.with_odometer(cmd.odometer, today), v.version, call.request)
        return ToolOutcome(result)

    def get_history(self, cmd: GetHistory, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        try:
            v = self._find(owner_id, cmd.alias)
        except _VehicleNotFoundError as exc:
            return _not_found(exc)
        events = self._events.list_for_vehicle(owner_id, v.vehicle_id, cmd.limit)
        if not events:
            return ToolOutcome.ok(servicios=[], nota="No hay servicios registrados.")
        return ToolOutcome.ok(
            servicios=[
                {
                    "fecha": format_date(e.occurred_on),
                    "descripcion": e.description,
                    "tipo": KIND_LABELS[e.kind] if e.kind else None,
                    "kilometraje": format_km(e.odometer.value) if e.odometer else None,
                    "costo": f"${e.cost.amount:,} MXN" if e.cost else None,
                }
                for e in events
            ]
        )

    def get_pending(self, cmd: GetPending, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        if cmd.alias is not None:
            try:
                vehicles: Sequence[Vehicle] = [self._find(owner_id, cmd.alias)]
            except _VehicleNotFoundError as exc:
                return _not_found(exc)
        else:
            vehicles = self._vehicles.list_for_owner(owner_id)
            if not vehicles:
                return ToolOutcome.ok(pendientes=[], nota=NO_VEHICLES)
        today = self._today()
        horizon = today + timedelta(days=REMINDER_WINDOW_DAYS)
        items: list[dict[str, object]] = []
        missing: list[dict[str, object]] = []
        for v in vehicles:
            known = _known_odometer(v)
            for plan in self._plans.list_for_vehicle(owner_id, v.vehicle_id):
                point = next_due(plan)
                by_date = due_within(point.on, today)
                remaining = km_remaining(plan, known) if known else None
                by_km = remaining is not None and remaining < KM_WARNING_THRESHOLD
                if by_date or by_km:
                    items.append(
                        {
                            "alias": v.alias,
                            "tipo": KIND_LABELS[plan.kind],
                            "fecha": format_date(point.on) if point.on else None,
                            "dias_restantes": (point.on - today).days if point.on else None,
                            "km_restantes": remaining,
                            "vencido": bool(point.on and point.on < today)
                            or (remaining is not None and remaining <= 0),
                        }
                    )
            policy = self._documents.get_policy(owner_id, v.vehicle_id)
            if policy and policy.expires_on <= horizon:
                items.append(
                    {
                        "alias": v.alias,
                        "tipo": "póliza de seguro",
                        "fecha": format_date(policy.expires_on),
                        "dias_restantes": (policy.expires_on - today).days,
                        "vencido": policy.expires_on < today,
                    }
                )
            card = self._documents.get_registration(owner_id, v.vehicle_id)
            absent = [
                label
                for label, doc in (("póliza de seguro", policy), ("tarjeta de circulación", card))
                if doc is None
            ]
            if absent:
                missing.append({"alias": v.alias, "faltan": absent})
            if card and card.expires_on and card.expires_on <= horizon:
                items.append(
                    {
                        "alias": v.alias,
                        "tipo": "tarjeta de circulación",
                        "fecha": format_date(card.expires_on),
                        "dias_restantes": (card.expires_on - today).days,
                        "vencido": card.expires_on < today,
                    }
                )
        # Spelled out in the result: the model trusts it more than the prompt, and an empty
        # list must not read as "verificación, tenencia and fines are up to date".
        # A document that isn't registered can't be "up to date": say which ones are missing.
        scope: dict[str, object] = {"incluye": PENDING_SCOPE, "no_incluye": NOT_TRACKED}
        if missing:
            scope["documentos_sin_registrar"] = missing
        if not items:
            return ToolOutcome.ok(
                pendientes=[],
                nota=f"Nada pendiente en los próximos {REMINDER_WINDOW_DAYS} días.",
                **scope,
            )
        return ToolOutcome.ok(pendientes=items, **scope)

    def set_plan(self, cmd: SetPlan, call: ToolCallContext) -> ToolOutcome:
        owner_id = _owner(call)
        try:
            v = self._find(owner_id, cmd.alias)
        except _VehicleNotFoundError as exc:
            return _not_found(exc)
        current = self._plans.get(owner_id, v.vehicle_id, cmd.kind)
        if current is None:
            plan = MaintenancePlan(
                owner_id=owner_id,
                vehicle_id=v.vehicle_id,
                kind=cmd.kind,
                interval=cmd.interval,
                last_done_on=self._today(),
                last_done_km=_known_odometer(v),
            )
        else:
            plan = replace(current, interval=cmd.interval)
        self._plans.save(plan, current.version if current else None, call.request)
        return ToolOutcome.ok(guardado=True, plan=_plan_summary(plan))
