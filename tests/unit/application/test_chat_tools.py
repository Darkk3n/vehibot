from collections.abc import Sequence
from dataclasses import replace
from datetime import date

import pytest
from app_fakes import CTX, OWNER, FakeCipher, FakeClock

from vehibot.application.errors import AlreadyExistsError, VersionConflictError
from vehibot.application.placeholders import PlaceholderVault
from vehibot.application.ports.context import RequestContext
from vehibot.application.tools.base import ToolCallContext, ToolOutcome
from vehibot.application.tools.registry import ToolRegistry
from vehibot.application.use_cases.chat_tools import NO_VEHICLES, ChatTools
from vehibot.domain.entities.documents import InsurancePolicy, RegistrationCard
from vehibot.domain.entities.event import ServiceEvent
from vehibot.domain.entities.owner import Owner
from vehibot.domain.entities.plan import MaintenancePlan
from vehibot.domain.entities.vehicle import Vehicle
from vehibot.domain.value_objects.enums import MaintenanceKind
from vehibot.domain.value_objects.ids import UserId, VehicleId

OTHER = UserId("01JF0000000000000000000009")

# --- in-memory repositories (owner-scoped, versioned, like the port contract) -------------


class Owners:
    def __init__(self) -> None:
        self.items: dict[UserId, Owner] = {}
        self.by_telegram: dict[int, UserId] = {}

    def get(self, owner_id: UserId) -> Owner | None:
        return self.items.get(owner_id)

    def find_by_telegram_id(self, telegram_id: int) -> Owner | None:
        uid = self.by_telegram.get(telegram_id)
        return self.items.get(uid) if uid else None

    def add(self, owner: Owner, telegram_id: int, ctx: RequestContext) -> Owner:
        if telegram_id in self.by_telegram:
            raise AlreadyExistsError("owner")
        saved = replace(owner, version=1)
        self.items[owner.user_id] = saved
        self.by_telegram[telegram_id] = owner.user_id
        return saved

    def update(self, owner: Owner, expected_version: int, ctx: RequestContext) -> Owner:
        raise NotImplementedError

    def telegram_chat_for(self, owner_id: UserId) -> int | None:
        return next((t for t, u in self.by_telegram.items() if u == owner_id), None)

    def link_telegram(self, owner_id: UserId, telegram_id: int, ctx: RequestContext) -> None:
        self.by_telegram.setdefault(telegram_id, owner_id)


class Vehicles:
    def __init__(self) -> None:
        self.items: dict[tuple[UserId, VehicleId], Vehicle] = {}

    def get(self, owner_id: UserId, vehicle_id: VehicleId) -> Vehicle | None:
        return self.items.get((owner_id, vehicle_id))

    def list_for_owner(self, owner_id: UserId) -> Sequence[Vehicle]:
        return [v for (o, _), v in self.items.items() if o == owner_id]

    def add(self, vehicle: Vehicle, ctx: RequestContext) -> Vehicle:
        saved = replace(vehicle, version=1)
        self.items[(vehicle.owner_id, vehicle.vehicle_id)] = saved
        return saved

    def update(self, vehicle: Vehicle, expected_version: int, ctx: RequestContext) -> Vehicle:
        current = self.items[(vehicle.owner_id, vehicle.vehicle_id)]
        if current.version != expected_version:
            raise VersionConflictError("vehicle")
        saved = replace(vehicle, version=expected_version + 1)
        self.items[(vehicle.owner_id, vehicle.vehicle_id)] = saved
        return saved

    def soft_delete(self, *args: object) -> None:
        raise NotImplementedError


class Documents:
    def __init__(self) -> None:
        self.policies: dict[tuple[UserId, VehicleId], InsurancePolicy] = {}
        self.cards: dict[tuple[UserId, VehicleId], RegistrationCard] = {}

    def get_policy(self, owner_id: UserId, vehicle_id: VehicleId) -> InsurancePolicy | None:
        return self.policies.get((owner_id, vehicle_id))

    def save_policy(
        self, policy: InsurancePolicy, expected_version: int | None, ctx: RequestContext
    ) -> InsurancePolicy:
        key = (policy.owner_id, policy.vehicle_id)
        current = self.policies.get(key)
        if (current.version if current else None) != expected_version:
            raise VersionConflictError("policy")
        saved = replace(policy, version=(expected_version or 0) + 1)
        self.policies[key] = saved
        return saved

    def get_registration(self, owner_id: UserId, vehicle_id: VehicleId) -> RegistrationCard | None:
        return self.cards.get((owner_id, vehicle_id))

    def save_registration(
        self, card: RegistrationCard, expected_version: int | None, ctx: RequestContext
    ) -> RegistrationCard:
        key = (card.owner_id, card.vehicle_id)
        current = self.cards.get(key)
        if (current.version if current else None) != expected_version:
            raise VersionConflictError("card")
        saved = replace(card, version=(expected_version or 0) + 1)
        self.cards[key] = saved
        return saved


class Events:
    def __init__(self) -> None:
        self.items: list[ServiceEvent] = []

    def add(self, event: ServiceEvent, ctx: RequestContext) -> ServiceEvent:
        self.items.append(event)
        return event

    def list_for_vehicle(
        self, owner_id: UserId, vehicle_id: VehicleId, limit: int = 20
    ) -> Sequence[ServiceEvent]:
        mine = [e for e in self.items if e.owner_id == owner_id and e.vehicle_id == vehicle_id]
        return sorted(mine, key=lambda e: e.occurred_on, reverse=True)[:limit]


class Plans:
    def __init__(self) -> None:
        self.items: dict[tuple[UserId, VehicleId, MaintenanceKind], MaintenancePlan] = {}

    def get(
        self, owner_id: UserId, vehicle_id: VehicleId, kind: MaintenanceKind
    ) -> MaintenancePlan | None:
        return self.items.get((owner_id, vehicle_id, kind))

    def list_for_vehicle(
        self, owner_id: UserId, vehicle_id: VehicleId
    ) -> Sequence[MaintenancePlan]:
        return [p for (o, v, _), p in self.items.items() if (o, v) == (owner_id, vehicle_id)]

    def save(
        self, plan: MaintenancePlan, expected_version: int | None, ctx: RequestContext
    ) -> MaintenancePlan:
        key = (plan.owner_id, plan.vehicle_id, plan.kind)
        current = self.items.get(key)
        if (current.version if current else None) != expected_version:
            raise VersionConflictError("plan")
        saved = replace(plan, version=(expected_version or 0) + 1)
        self.items[key] = saved
        return saved


class Ids:
    def __init__(self) -> None:
        self.n = 100

    def new_ulid(self) -> str:
        self.n += 1
        return f"01JF{self.n:022d}"


class World:
    def __init__(self) -> None:
        self.owners, self.vehicles, self.documents = Owners(), Vehicles(), Documents()
        self.events, self.plans, self.cipher = Events(), Plans(), FakeCipher()
        tools = ChatTools(self.owners, self.vehicles, self.documents, self.events, self.plans,
                          self.cipher, Ids(), FakeClock())  # fmt: skip
        self.registry = ToolRegistry(tools.handlers())
        self.vault = PlaceholderVault()

    def run(self, tool: str, owner: UserId | None = OWNER, telegram_id: int | None = None,
            **args: object) -> ToolOutcome:  # fmt: skip
        call = ToolCallContext(CTX, owner, self.vault, telegram_id=telegram_id)
        return self.registry.execute(tool, args, call)

    def vocho(self, **extra: object) -> ToolOutcome:
        args: dict[str, object] = {"alias": "Vocho", "marca": "Volkswagen", "modelo": "Sedán",
                                   "anio": 2001, "km": 85000, "placa": "abc-123-d"}  # fmt: skip
        args.update(extra)
        return self.run("registrar_vehiculo", **args)


@pytest.fixture
def w() -> World:
    return World()


# --- owner -------------------------------------------------------------------------------


def test_registration_creates_once_per_telegram_id(w: World) -> None:
    first = w.run("registrar_usuario", owner=None, telegram_id=555, nombre="Ana")
    assert first.content == {"registrado": True, "nombre": "Ana"}
    assert first.registered_owner is not None
    again = w.run("registrar_usuario", owner=None, telegram_id=555, nombre="Ana")
    assert again.registered_owner == first.registered_owner
    assert "555" not in str(first.content)  # the Telegram id is never returned


def test_registration_needs_telegram(w: World) -> None:
    outcome = w.run("registrar_usuario", owner=None, nombre="Ana")
    assert outcome.is_error and "Telegram" in str(outcome.content)


# --- vehicles ----------------------------------------------------------------------------


def test_register_vehicle_seals_plate_and_creates_default_plans(w: World) -> None:
    outcome = w.vocho()
    assert not outcome.is_error and outcome.content["placa_guardada"] is True
    (vehicle,) = w.vehicles.list_for_owner(OWNER)
    assert vehicle.plate is not None and vehicle.plate.ciphertext == b"ct:ABC123D"
    assert len(w.plans.list_for_vehicle(OWNER, vehicle.vehicle_id)) == 5
    assert "ABC123D" not in str(outcome.content)


def test_alias_must_be_unique_ignoring_case_and_accents(w: World) -> None:
    w.run("registrar_vehiculo", alias="Camión", marca="Ford", modelo="F150", anio=2010)
    dup = w.run("registrar_vehiculo", alias="camion", marca="Ford", modelo="F150", anio=2010)
    assert dup.is_error and "alias" in str(dup.content)


def test_get_vehicle_returns_placeholders_and_scopes_by_owner(w: World) -> None:
    w.vocho()
    outcome = w.run("consultar_vehiculo", alias="vocho")
    assert outcome.content["placa"] == "{{PLACA:1}}"
    assert outcome.content["vin"] == "no registrado"
    assert outcome.content["kilometraje"] == "85,000 km"
    other = w.run("consultar_vehiculo", owner=OTHER, alias="Vocho")
    assert other.is_error and other.content["error"] == NO_VEHICLES


def test_get_vehicle_returns_only_the_requested_fields(w: World) -> None:
    w.vocho(vin="3VWFE21C04M000001")
    outcome = w.run("consultar_vehiculo", alias="Vocho", campos=["placa"])
    assert outcome.content == {"alias": "Vocho", "placa": "{{PLACA:1}}"}
    # The VIN was not asked for, so no marker was held for it: the first one is VIN:1.
    vin = w.run("consultar_vehiculo", alias="Vocho", campos="vin")
    assert vin.content == {"alias": "Vocho", "vin": "{{VIN:1}}"}
    km = w.run("consultar_vehiculo", alias="Vocho", campos=["kilometraje"])
    assert set(km.content) == {"alias", "kilometraje", "kilometraje_al"}


def test_get_vehicle_rejects_unknown_fields(w: World) -> None:
    w.vocho()
    outcome = w.run("consultar_vehiculo", alias="Vocho", campos=["poliza"])
    assert outcome.is_error and "campos" in str(outcome.content["error"])


def test_unknown_alias_lists_the_real_ones(w: World) -> None:
    w.vocho()
    outcome = w.run("consultar_vehiculo", alias="Tsuru")
    assert outcome.is_error and "Vocho" in str(outcome.content)


def test_list_vehicles(w: World) -> None:
    assert w.run("listar_vehiculos").content["nota"] == NO_VEHICLES
    w.vocho()
    assert w.run("listar_vehiculos").content["vehiculos"] == [
        {"alias": "Vocho", "marca": "Volkswagen", "modelo": "Sedán", "anio": 2001}
    ]


def test_odometer_update_warns_and_never_goes_back(w: World) -> None:
    w.vocho()
    outcome = w.run("actualizar_kilometraje", alias="Vocho", km=94500)
    assert outcome.content["avisos"] == [
        {"tipo": "cambio de aceite", "km_restantes": 500, "vencido": False},
        {"tipo": "rotación de llantas", "km_restantes": 500, "vencido": False},
    ]
    back = w.run("actualizar_kilometraje", alias="Vocho", km=90000)
    assert back.is_error


# --- documents ---------------------------------------------------------------------------


def test_policy_is_saved_sealed_and_replaced_with_its_version(w: World) -> None:
    w.vocho()
    args = {"alias": "Vocho", "aseguradora": "GNP", "numero": "POL-1", "inicio": "2026-01-01"}
    first = w.run("guardar_poliza", fin="2027-01-01", **args)
    assert first.content["vence"] == "1 de enero de 2027"
    second = w.run("guardar_poliza", fin="2027-06-01", **args)
    no_start = w.run("guardar_poliza", alias="Vocho", aseguradora="GNP", numero="POL-2",
                     fin="2027-07-01")  # fmt: skip
    assert not no_start.is_error and "inicio" not in no_start.content
    assert second.content["reemplazo_anterior"] is True
    docs = w.run("consultar_documentos", alias="Vocho").content
    assert docs["poliza"]["numero"] == "{{POLIZA:1}}"  # type: ignore[index]
    assert docs["tarjeta_circulacion"] is None


def test_registration_card_without_expiry(w: World) -> None:
    w.vocho()
    outcome = w.run("guardar_tarjeta_circulacion", alias="Vocho", numero="TC123456")
    assert outcome.content["vence"] == "sin vencimiento"


# --- services and plans ------------------------------------------------------------------


def test_logging_an_oil_change_resets_the_plan_and_odometer(w: World) -> None:
    w.vocho()
    outcome = w.run("registrar_servicio", alias="Vocho", fecha="2026-12-11",
                    descripcion="Cambio de aceite", tipo="cambio_aceite", km=85300,
                    costo=900)  # fmt: skip
    assert outcome.content["plan_reiniciado"] == {
        "tipo": "cambio de aceite",
        "cada": "10,000 km o 6 meses",
        "proxima_fecha": "11 de junio de 2027",
        "proximo_km": "95,300 km",
    }
    (vehicle,) = w.vehicles.list_for_owner(OWNER)
    assert vehicle.odometer.value == 85300
    history = w.run("consultar_historial", alias="Vocho").content["servicios"]
    assert history[0]["costo"] == "$900.00 MXN"  # type: ignore[index]


def test_service_checks_date_and_km(w: World) -> None:
    w.run("registrar_vehiculo", alias="Tsuru", marca="Nissan", modelo="Tsuru", anio=2015)
    future = w.run("registrar_servicio", alias="Tsuru", fecha="2026-12-31", descripcion="x")
    assert future.is_error
    no_km = w.run("registrar_servicio", alias="Tsuru", fecha="2026-12-11",
                  descripcion="aceite", tipo="cambio_aceite")  # fmt: skip
    assert no_km.is_error and "kilometraje" in str(no_km.content)
    assert w.events.items == []  # nothing half-saved
    battery = w.run("registrar_servicio", alias="Tsuru", fecha="2026-12-11",
                    descripcion="Batería nueva", tipo="bateria")  # fmt: skip
    assert not battery.is_error  # months-only plan needs no km


def test_past_service_without_km_asks_for_it(w: World) -> None:
    w.vocho()
    outcome = w.run("registrar_servicio", alias="Vocho", fecha="2026-12-01",
                    descripcion="Aceite", tipo="cambio_aceite")  # fmt: skip
    assert outcome.is_error and "kilometraje" in str(outcome.content)
    today = w.run("registrar_servicio", alias="Vocho", fecha="2026-12-12",
                  descripcion="Aceite", tipo="cambio_aceite")  # fmt: skip
    assert today.content["plan_reiniciado"]["proximo_km"] == "95,000 km"  # type: ignore[index]


def test_older_service_is_recorded_without_moving_the_plan_back(w: World) -> None:
    w.vocho()
    w.run("registrar_servicio", alias="Vocho", fecha="2026-12-11", descripcion="Aceite",
          tipo="cambio_aceite", km=85300)  # fmt: skip
    outcome = w.run("registrar_servicio", alias="Vocho", fecha="2026-01-10",
                    descripcion="Aceite", tipo="cambio_aceite", km=80000)  # fmt: skip
    assert "plan_reiniciado" not in outcome.content and len(w.events.items) == 2


def test_pending_states_its_scope_and_unregistered_documents(w: World) -> None:
    w.vocho()
    empty = w.run("consultar_pendientes").content
    assert "verificación" in str(empty["no_incluye"]) and "tenencia" in str(empty["no_incluye"])
    assert empty["documentos_sin_registrar"] == [
        {"alias": "Vocho", "faltan": ["póliza de seguro", "tarjeta de circulación"]}
    ]
    w.run("guardar_poliza", alias="Vocho", aseguradora="GNP", numero="POL-1",
          inicio="2026-01-01", fin="2027-06-30")  # fmt: skip
    after = w.run("consultar_pendientes").content
    assert after["documentos_sin_registrar"] == [
        {"alias": "Vocho", "faltan": ["tarjeta de circulación"]}
    ]


def test_pending_covers_plans_by_date_and_km_and_documents(w: World) -> None:
    w.vocho()
    assert w.run("consultar_pendientes").content["pendientes"] == []
    (vehicle,) = w.vehicles.list_for_owner(OWNER)
    oil = w.plans.get(OWNER, vehicle.vehicle_id, MaintenanceKind.OIL_CHANGE)
    assert oil is not None
    w.plans.items[(OWNER, vehicle.vehicle_id, oil.kind)] = replace(
        oil, last_done_on=date(2026, 6, 20)
    )
    w.run("guardar_poliza", alias="Vocho", aseguradora="GNP", numero="POL-1",
          inicio="2026-01-01", fin="2026-12-20")  # fmt: skip
    items = w.run("consultar_pendientes", alias="Vocho").content["pendientes"]
    kinds = {i["tipo"] for i in items}  # type: ignore[union-attr]
    assert kinds == {"cambio de aceite", "póliza de seguro"}


def test_set_plan_changes_interval(w: World) -> None:
    w.vocho()
    outcome = w.run("configurar_mantenimiento", alias="Vocho", tipo="cambio_aceite",
                    cada_km=5000)  # fmt: skip
    assert outcome.content["plan"]["cada"] == "5,000 km"  # type: ignore[index]
