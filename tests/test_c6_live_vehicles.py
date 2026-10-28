"""Phase C6 tests for the live vehicle feed: row mapping, the JSON contract the UI parses,
and the route's gating. No database, no network.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.core import admin_ui
from app.core.config import settings
from app.db import get_db
from app.main import app
from app.services import live_vehicles
from app.services.live_vehicles import row_to_vehicle

ADMIN_EMAIL = "portal@example.test"
ADMIN_PASSWORD = "portal-test-password"


def _row(**overrides):
    values = {
        "id": 1229,
        "name": "864547031989275",
        "uniqueid": "864547031989275",
        "status": "online  ",
        "lastupdate": datetime(2026, 10, 27, 11, 23, 48),
        "disabled": False,
        "device_attributes": '{"fuelCapacity":60,"ignition":true}',
        "latitude": 28.9551983,
        "longitude": 70.6579916,
        "speed": 25.917936,
        "course": 12.5,
        "address": None,
        "valid": True,
        "position_attributes": '{"alarm":"sos","ignition":"true"}',
        "servertime": datetime(2026, 10, 27, 11, 23, 40),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


# --- mapping -----------------------------------------------------------------

def test_mapped_row_carries_the_keys_script_js_reads():
    payload = row_to_vehicle(_row())
    for key in ("id", "name", "uniqueId", "status", "lastUpdate", "attributes",
                "device_attributes", "latitude", "longitude", "speed"):
        assert key in payload
    assert payload["uniqueId"] == "864547031989275"
    assert payload["speed"] == 25.917936


def test_padded_status_is_trimmed_and_blank_status_becomes_unknown():
    assert row_to_vehicle(_row(status="offline ")).get("status") == "offline"
    assert row_to_vehicle(_row(status=None))["status"] == "unknown"


def test_position_attributes_are_parsed_into_the_object_the_ui_probes():
    # getVehicleStatus() reads v.attributes.alarm / .ignition, so this must be an object.
    payload = row_to_vehicle(_row())
    assert payload["attributes"]["alarm"] == "sos"
    assert payload["device_attributes"]["ignition"] is True


@pytest.mark.parametrize(
    "raw,expected", [('{"a":1}', {"a": 1}), (None, {}), ({"a": 1}, {"a": 1})]
)
def test_attributes_accept_string_object_or_null(raw, expected):
    assert row_to_vehicle(_row(position_attributes=raw))["attributes"] == expected


@pytest.mark.parametrize("raw", ["not json", "[1,2]", "123"])
def test_unparseable_attributes_degrade_to_empty_instead_of_raising(raw):
    assert row_to_vehicle(_row(position_attributes=raw))["attributes"] == {}


def test_device_without_a_position_still_lists_with_zeroed_coordinates():
    # The map skips a marker unless latitude AND longitude are truthy; 0/0 is how the
    # original feed expressed "no position", and the row must not disappear.
    payload = row_to_vehicle(
        _row(latitude=None, longitude=None, speed=None, course=None,
             address=None, position_attributes=None, servertime=None)
    )
    assert payload["latitude"] == 0 and payload["longitude"] == 0
    assert payload["speed"] == 0
    assert payload["address"] == "No Position Data"
    assert payload["positionTime"] is None


def test_valid_fix_flag_reaches_the_popup_and_the_health_score():
    # script.js: `vehicle.valid ? 'Active' : 'Lost'` (popup, detail panel, health score).
    assert row_to_vehicle(_row())["valid"] is True
    assert row_to_vehicle(_row(valid=False))["valid"] is False
    assert row_to_vehicle(_row(valid=None))["valid"] is False


def test_an_absent_position_row_reports_no_gps_fix():
    payload = row_to_vehicle(_row(latitude=None, longitude=None, speed=None,
                                  course=None, address=None, position_attributes=None,
                                  valid=True))
    assert payload["valid"] is False


def test_traccar_wall_clock_is_shipped_with_its_real_offset():
    # tc_devices.lastupdate / tc_positions.servertime are `timestamp without time zone` holding
    # UTC+5. Bare ISO strings are parsed as browser-local, so the portal only aged a fleet
    # correctly on a machine already set to Karachi time.
    payload = row_to_vehicle(_row())
    assert payload["lastUpdate"].utcoffset() == timedelta(hours=5)
    assert payload["positionTime"].utcoffset() == timedelta(hours=5)
    assert payload["lastUpdate"].isoformat() == "2026-10-27T11:23:48+05:00"


def test_an_already_offset_timestamp_is_left_alone():
    aware = datetime(2026, 10, 27, 6, 23, 48, tzinfo=timezone.utc)
    assert row_to_vehicle(_row(lastupdate=aware))["lastUpdate"] == aware


def test_no_vin_make_or_model_is_invented():
    payload = row_to_vehicle(_row())
    assert not {"vin", "make", "model", "year"} & set(payload)


def test_list_live_vehicles_passes_the_limit_and_returns_a_bare_list():
    async def scenario():
        session = MagicMock()
        session.execute = AsyncMock(
            return_value=MagicMock(all=lambda: [_row(id=1), _row(id=2)])
        )
        result = await live_vehicles.list_live_vehicles(session, limit=100)
        assert [v["id"] for v in result] == [1, 2]
        assert session.execute.await_args.args[1] == {"limit": 100}
    asyncio.run(scenario())


# --- route -------------------------------------------------------------------

def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal")


@pytest.fixture
def portal_settings(monkeypatch):
    monkeypatch.setattr(settings, "admin_ui_email", ADMIN_EMAIL, raising=False)
    monkeypatch.setattr(settings, "admin_ui_password", ADMIN_PASSWORD, raising=False)
    admin_ui._tokens.clear()
    yield
    admin_ui._tokens.clear()


def test_live_route_is_gated_then_serves_the_array(portal_settings, monkeypatch):
    from app.services import vehicle_registry as registry

    rows = [_row(id=42), _row(id=43)]
    listed = AsyncMock(return_value=[row_to_vehicle(r) for r in rows])
    monkeypatch.setattr(live_vehicles, "list_live_vehicles", listed)
    monkeypatch.setattr(
        registry, "list_vehicles", AsyncMock(return_value={"items": [], "total": 0})
    )
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            assert (await client.get("/api/v1/vehicles/live")).status_code == 401

            login = await client.post(
                "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            response = await client.get("/api/v1/vehicles/live?limit=500", headers=headers)
            assert response.status_code == 200
            body = response.json()
            assert isinstance(body, list)  # script.js: Array.isArray(vehiclesData)
            assert [v["id"] for v in body] == [42, 43]
            assert listed.await_args.kwargs == {"limit": 500}

            # The UI's smallest caller asks for 100; the cap rejects a runaway limit.
            assert (await client.get("/api/v1/vehicles/live?limit=0", headers=headers)).status_code == 422
            assert (await client.get(
                "/api/v1/vehicles/live?limit=99999", headers=headers
            )).status_code == 422

            # The registry route must not be shadowed by the new literal path.
            assert (await client.get("/api/v1/vehicles", headers=headers)).status_code == 200
    asyncio.run(scenario())
    app.dependency_overrides.clear()


def test_the_wire_json_carries_the_offset_and_the_fix_flag(portal_settings, monkeypatch):
    """The offset and `valid` only help if they survive serialization."""
    from app.services import vehicle_registry as registry

    monkeypatch.setattr(
        live_vehicles, "list_live_vehicles",
        AsyncMock(return_value=[row_to_vehicle(_row(valid=False))]),
    )
    monkeypatch.setattr(
        registry, "list_vehicles", AsyncMock(return_value={"items": [], "total": 0})
    )
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            login = await client.post(
                "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            raw = (await client.get("/api/v1/vehicles/live", headers=headers)).text
            assert '"lastUpdate":"2026-10-27T11:23:48+05:00"' in raw
            assert '"positionTime":"2026-10-27T11:23:40+05:00"' in raw
            assert '"valid":false' in raw
    asyncio.run(scenario())
    app.dependency_overrides.clear()
