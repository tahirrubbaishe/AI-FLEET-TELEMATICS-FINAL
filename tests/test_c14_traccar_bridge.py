"""Phase C14 tests: the Traccar bridge column, the Traccar-primary picker, the lazy mirror.

Still no database and no network. The service is driven by a scripted session that records every
statement, because the point of this phase is *which* key an assignment is stored against: a Traccar
device id must never reach `business.driver_vehicle_assignment.vehicle_id` — registry ids and device
ids are two sequences that genuinely overlap on this fleet (device 16 and registry row 16 both
exist), so such a row would silently point at the wrong vehicle.
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import Integer

from app.api.admin_ui import portal_assign_to_driver
from app.models.business import Driver
from app.models.business_vehicle import VehicleRegistry
from app.schemas.admin_ui import PortalAssignAllRequest, PortalAssignRequest
from app.services import vehicle_registry as registry

REPO = Path(__file__).resolve().parents[1]


class _FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def all(self) -> list:
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _FakeDb:
    def __init__(self, *responses: list) -> None:
        self._responses = list(responses)
        self.statements: list[str] = []
        self.params: list = []
        self.commits = 0

    async def execute(self, statement, params=None):
        self.statements.append(" ".join(str(statement).split()))
        self.params.append(params)
        if not self._responses:
            raise AssertionError("the service ran more statements than the test supplied")
        return _FakeResult(self._responses.pop(0))

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        pass

    def wrote_to(self, table: str) -> bool:
        return any(f"insert into {table}" in s.lower() for s in self.statements)

    def ran(self, fragment: str) -> bool:
        return any(fragment in s for s in self.statements)


def _vehicle(vehicle_id: int, registration: str, device_id: int | None) -> VehicleRegistry:
    return VehicleRegistry(id=vehicle_id, registration=registration,
                           traccar_device_id=device_id, status="active")


def _device_row(device_id: int, name: str, vehicle_id: int | None, status: str = "online   "):
    return SimpleNamespace(device_id=device_id, name=name, uniqueid=f"99999{device_id}",
                           status=status, vehicle_id=vehicle_id, registry_status=None)


# ---------------------------------------------------------------- the ORM mapping

def test_the_bridge_column_is_mapped_and_nullable():
    column = VehicleRegistry.__table__.c["traccar_device_id"]
    assert column.nullable is True
    assert isinstance(column.type, Integer)  # the same width Traccar's own id uses


# ---------------------------------------------------------------- the picker (TASK 2)

def test_available_list_is_traccar_primary_and_keeps_registry_only_rows():
    db = _FakeDb(
        [_device_row(9257, "Driver: Tahira D", None), _device_row(16, "Tanker", 4)],
        [SimpleNamespace(id=16, registration="CX-2192", status="active")],
        [(4, "Rubbaishe", 10), (16, "Tahira D", 9)],
    )
    payload = asyncio.run(registry.list_available_vehicles(db, limit=5000))

    # One statement per source, and the device query is the Traccar table with the portal's own
    # disabled filter — not `business.vehicle_registry`, which held a single row.
    assert db.ran("FROM public.tc_devices d")
    assert db.ran("WHERE d.disabled = false")
    assert db.ran("traccar_device_id IS NULL")
    assert db.params[0] == {"limit": 5000}

    items = payload["items"]
    assert [i["device_id"] for i in items] == [9257, 16, None]
    assert [i["name"] for i in items] == ["Driver: Tahira D", "Tanker", "CX-2192"]
    assert set(payload) == {"items", "total", "returned", "traccar_devices", "registry_only"}
    assert (payload["total"], payload["traccar_devices"], payload["registry_only"]) == (3, 2, 1)


def test_an_unmirrored_device_reports_no_local_id():
    """`id`/`vehicle_id` stay null until a registry row exists; the client posts `device_id`."""
    db = _FakeDb([_device_row(9257, "Tanker One", None)], [], [])
    item = asyncio.run(registry.list_available_vehicles(db, limit=5000))["items"][0]
    assert item["vehicle_id"] is None
    assert item["id"] is None
    assert item["device_id"] == 9257
    assert item["is_traccar_device"] is True
    assert item["is_mirrored"] is False


def test_a_registry_backed_device_reports_both_keys():
    db = _FakeDb([_device_row(9257, "Tanker One", 4)], [], [(4, "Tahira D", 9)])
    item = asyncio.run(registry.list_available_vehicles(db, limit=5000))["items"][0]
    assert (item["device_id"], item["vehicle_id"], item["id"]) == (9257, 4, 4)
    assert item["is_mirrored"] is True
    assert item["assigned_driver_name"] == "Tahira D"


def test_device_status_is_trimmed_and_a_blank_name_still_reads():
    db = _FakeDb([_device_row(9257, None, None)], [], [])
    item = asyncio.run(registry.list_available_vehicles(db, limit=5000))["items"][0]
    assert item["status"] == "online"  # the char column pads it; the UI compares to 'online'
    assert item["name"] == "Device 9257"


def test_registry_only_rows_are_the_hand_added_vehicles():
    db = _FakeDb([], [SimpleNamespace(id=16, registration="CX-2192", status="active")],
                 [(16, "Tahira D", 9)])
    item = asyncio.run(registry.list_available_vehicles(db, limit=5000))["items"][0]
    assert item["device_id"] is None
    assert item["is_traccar_device"] is False
    assert item["name"] == "CX-2192"
    assert item["assigned_driver_name"] == "Tahira D"


def test_no_local_ids_means_no_driver_name_lookup():
    """Nothing is mirrored yet, so the assignment join is not run at all."""
    db = _FakeDb([_device_row(9257, "Tanker", None)], [], [])
    asyncio.run(registry.list_available_vehicles(db, limit=5000))
    assert len(db.statements) == 2  # devices, then registry-only rows


# ---------------------------------------------------------------- the lazy mirror (TASK 3)

def test_a_mirrored_device_needs_only_a_lookup():
    db = _FakeDb([_vehicle(4, "Tanker One", 9257)])
    assert asyncio.run(registry.mirror_traccar_device(db, device_id=9257)) == (4, "Tanker One", False)
    assert db.commits == 0
    assert not db.wrote_to("business.vehicle_registry")


def test_a_new_device_is_mirrored_by_name():
    db = _FakeDb([], [SimpleNamespace(name="Tanker One", uniqueid="999")], [], [4])
    vehicle_id, registration, created = asyncio.run(
        registry.mirror_traccar_device(db, device_id=9257)
    )
    assert (vehicle_id, registration, created) == (4, "Tanker One", True)
    assert db.commits == 1  # get_db never commits; without it the mirror would vanish
    insert = [s for s in db.statements if s.lower().startswith("insert into")][-1]
    assert "business.vehicle_registry" in insert
    assert "traccar_device_id" in insert
    assert "status" in insert


def test_the_bridge_is_looked_up_before_anything_is_inserted():
    db = _FakeDb([_vehicle(4, "Tanker One", 9257)])
    asyncio.run(registry.mirror_traccar_device(db, device_id=9257))
    assert "traccar_device_id" in db.statements[0]
    assert "public.tc_devices" not in db.statements[0]


def test_a_taken_registration_is_disambiguated_not_overwritten():
    """30 devices share a name in 10 groups, so the bare name is not a free key. Updating the row
    that holds it would hijack a vehicle the portal added by hand."""
    db = _FakeDb([], [SimpleNamespace(name="Tanker One", uniqueid="999")], [16], [], [17])
    vehicle_id, registration, created = asyncio.run(
        registry.mirror_traccar_device(db, device_id=9257)
    )
    assert registration == "Tanker One #9257"
    assert (vehicle_id, created) == (17, True)
    assert db.wrote_to("business.vehicle_registry")
    assert not any(s.lower().startswith("update") for s in db.statements)


def test_a_device_name_longer_than_the_column_is_clamped():
    long_name = "VOLVO TRUCK CARRIER " * 5
    db = _FakeDb([], [SimpleNamespace(name=long_name, uniqueid="999")], [], [18])
    _, registration, _ = asyncio.run(registry.mirror_traccar_device(db, device_id=9257))
    assert registration == long_name[:50]
    assert len(registration) <= 50


def test_an_unknown_device_is_a_404_not_a_row_of_nothings_own_name():
    db = _FakeDb([], [])
    with pytest.raises(LookupError, match="Traccar device not found"):
        asyncio.run(registry.mirror_traccar_device(db, device_id=999999))
    assert not db.wrote_to("business.vehicle_registry")
    assert db.commits == 0


def test_a_concurrent_mirror_re_reads_the_winner_instead_of_duplicating():
    winner = _vehicle(4, "Tanker One", 9257)
    db = _FakeDb([], [SimpleNamespace(name="Tanker One", uniqueid="999")], [], [], [winner])
    got = asyncio.run(registry.mirror_traccar_device(db, device_id=9257))
    assert got == (4, "Tanker One", False)  # ON CONFLICT DO NOTHING returned no row


# ---------------------------------------------------------------- assignment by device

def _assigned(db=None, *, driver_id: int, vehicle_id: int, assigned_by: int | None = None) -> dict:
    return {"assignment_id": 8, "status": "assigned", "vehicle_id": vehicle_id,
            "driver_id": driver_id, "ended_previous": 1, "total_vehicles": 1}


def test_assigning_a_device_stores_the_local_registry_id(monkeypatch):
    db = _FakeDb()
    monkeypatch.setattr(registry, "get_driver", AsyncMock(return_value=Driver(id=9, email="d")))
    monkeypatch.setattr(registry, "mirror_traccar_device",
                        AsyncMock(return_value=(4, "Tanker One", True)))
    assign = AsyncMock(side_effect=_assigned)
    monkeypatch.setattr(registry, "assign_driver_vehicle", assign)

    result = asyncio.run(registry.assign_driver_vehicle_by_device(
        db, driver_id=9, device_id=9257, assigned_by=None
    ))

    assert assign.await_args.kwargs["vehicle_id"] == 4  # never the Traccar device id
    assert result["vehicle_id"] == 4
    assert result["device_id"] == 9257
    assert result["mirrored"] is True
    assert result["registration"] == "Tanker One"


def test_an_unknown_driver_never_mirrors_a_vehicle(monkeypatch):
    """Otherwise a typo'd driver id would leave a permanent registry row behind."""
    db = _FakeDb()
    monkeypatch.setattr(registry, "get_driver", AsyncMock(return_value=None))
    mirror = AsyncMock()
    monkeypatch.setattr(registry, "mirror_traccar_device", mirror)

    with pytest.raises(LookupError, match="Driver not found"):
        asyncio.run(registry.assign_driver_vehicle_by_device(
            db, driver_id=999, device_id=9257, assigned_by=None
        ))
    mirror.assert_not_awaited()


# ---------------------------------------------------------------- the request contract

def test_driver_body_takes_one_local_row_id():
    assert PortalAssignRequest(vehicle_id=16).vehicle_id == 16


def test_device_body_takes_one_traccar_id():
    assert PortalAssignRequest(device_id=9257).device_id == 9257


def test_device_body_names_the_driver_in_the_path_instead():
    payload = PortalAssignAllRequest(driver_id=9, device_id=9257)
    assert (payload.driver_id, payload.device_id, payload.vehicle_id) == (9, 9257, None)


@pytest.mark.parametrize("model", [PortalAssignRequest, PortalAssignAllRequest])
@pytest.mark.parametrize("body", [{}, {"vehicle_id": 4, "device_id": 9257}])
def test_neither_key_and_both_keys_are_rejected(model, body):
    """One id from two overlapping sequences is ambiguous, so it is a 422, not a guess."""
    with pytest.raises(ValidationError):
        model(**({"driver_id": 9} if model is PortalAssignAllRequest else {}), **body)


@pytest.mark.parametrize("body", [{"vehicle_id": "the tanker"}, {"device_id": "9257 or 16?"}])
def test_ids_must_be_numbers_not_free_text(body):
    with pytest.raises(ValidationError):
        PortalAssignRequest(**body)


@pytest.mark.parametrize(
    "body,expected",
    [({"device_id": 9257}, "by_device"), ({"vehicle_id": 4}, "by_id")],
)
def test_the_route_chooses_the_service_by_the_key_it_was_given(monkeypatch, body, expected):
    calls = []
    monkeypatch.setattr(
        registry, "assign_driver_vehicle_by_device",
        AsyncMock(side_effect=lambda db, **kw: calls.append("by_device") or _assigned(driver_id=9, vehicle_id=4)),
    )
    monkeypatch.setattr(
        registry, "assign_driver_vehicle",
        AsyncMock(side_effect=lambda db, **kw: calls.append("by_id") or _assigned(driver_id=9, vehicle_id=4)),
    )
    payload = PortalAssignRequest(**body)
    result = asyncio.run(portal_assign_to_driver(9, payload, db=_FakeDb()))
    assert calls == [expected]
    assert result["assignment_id"] == 8


def test_an_unresolvable_device_is_a_404_not_a_500(monkeypatch):
    async def raise_lookup(db, **kwargs):
        raise LookupError("Traccar device not found")

    monkeypatch.setattr(registry, "assign_driver_vehicle_by_device", raise_lookup)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(portal_assign_to_driver(
            9, PortalAssignRequest(device_id=999999), db=_FakeDb()
        ))
    assert exc_info.value.status_code == 404


# ---------------------------------------------------------------- the client contract

SCRIPT = (REPO / "static" / "script.js").read_text(encoding="utf-8")
INDEX = (REPO / "static" / "index.html").read_text(encoding="utf-8")


def test_the_modal_posts_the_key_that_matches_the_row():
    assert "device_id: vehicle.device_id" in SCRIPT
    assert "vehicle_id: vehicle.vehicle_id" in SCRIPT
    # The old body sent whichever number the row happened to carry as `vehicle_id`.
    assert "JSON.stringify({ vehicle_id: vehicleId })" not in SCRIPT


def test_the_picker_still_reads_the_available_envelope():
    assert "fetch('/api/v1/drivers/vehicles/available'" in SCRIPT


def test_the_script_version_is_bumped_so_the_portal_does_not_reuse_the_cached_modal():
    assert 'script.js?v=11.15' in INDEX
