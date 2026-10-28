"""Phase C10 tests: the Vehicle Intel contract `loadVehicleIntel()` parses, the no-fabrication
rule for technical specs, the alert bell's unread-count poll, and the gating of both new routes.
No database, no network.
"""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from app.core import admin_ui
from app.core.config import settings
from app.db import get_db
from app.main import app
from app.services import vehicle_intel
from app.services.vehicle_intel import build_payload

ADMIN_EMAIL = "portal@example.test"
ADMIN_PASSWORD = "portal-test-password"

# Every key `loadVehicleIntel()` reads off the response body (script.js:5013-5220).
JS_READ_KEYS = (
    "vin",
    "vin_source",
    "badge",
    "is_incomplete",
    "specs",
    "odometer_km",
    "profile_status",
    "overspeed_count",
    "fdb_data",
    "gps_summary",
    "recent_alerts",
    "depreciation",
)


def _device(**overrides):
    """The joined device+position row `POSITION_QUERY` returns, as a mapping."""
    values = {
        "id": 9229,
        "name": "HINO-048123",
        "uniqueid": "864547031989275",
        "status": "online ",
        "lastupdate": datetime(2026, 10, 27, 15, 4, 12),
        "category": "heavy",
        "latitude": 24.861,
        "longitude": 67.009,
        "speed": 14.2,
        "address": "Shahrah-e-Faisal, Karachi",
        "position_attributes": '{"totalDistance":4180016.05,"ignition":true,"motion":true}',
        "distance_m": 4180016.05,
    }
    values.update(overrides)
    return values


def _registry(**overrides):
    values = {"vin": "MR0C152Z8LJ012345", "make": "Hino", "model": "XZU132", "year": 2019,
              "fuel_type": "diesel", "status": "active"}
    values.update(overrides)
    return values


def _event_row(**overrides):
    values = {"id": 665001, "type": "deviceMoving",
              "eventtime": datetime(2026, 10, 27, 14, 58, 3), "alarm": None}
    values.update(overrides)
    return SimpleNamespace(**values)


def _result(value=None, all_=None):
    """Answer both `.one()`/`.mappings()` and `.all()`, the shapes `get_intel` uses."""
    mappings = SimpleNamespace(one=lambda: dict(value), one_or_none=lambda: value)
    return MagicMock(one=lambda: value, all=lambda: all_ or [], mappings=lambda: mappings)


def _session(device, registry, counts, recent_rows=(), events_error=None):
    """A stand-in AsyncSession answering by statement identity, so a test pins the SQL used."""

    async def execute(statement, params=None):
        if statement is vehicle_intel.POSITION_QUERY:
            return _result(device)
        if statement is vehicle_intel.REGISTRY_QUERY:
            return _result(registry)
        if statement is vehicle_intel.EVENT_COUNTS_QUERY:
            if events_error is not None:
                raise events_error
            return _result(counts)
        if statement is vehicle_intel.RECENT_EVENTS_QUERY:
            if events_error is not None:
                raise events_error
            return _result(all_=recent_rows)
        raise AssertionError("get_intel ran an unexpected statement")

    return MagicMock(execute=execute)


# --- the contract loadVehicleIntel() parses -----------------------------------

def test_intel_carries_every_key_the_module_reads():
    payload = build_payload(_device(), {"overspeed": 3}, [_event_row()], _registry())
    for key in JS_READ_KEYS:
        assert key in payload, key


def test_the_header_fallback_object_is_a_valid_live_shaped_vehicle():
    """script.js:5038 uses this response as a `latestVehicles` entry when the array is empty."""
    payload = build_payload(_device(), {}, [], None)
    for key in ("id", "name", "uniqueId", "status", "lastUpdate", "latitude", "longitude",
                "speed", "attributes"):
        assert key in payload, key
    assert payload["status"] == "online"
    assert payload["attributes"]["ignition"] is True


def test_odometer_is_kilometres_from_the_metres_traccar_stores():
    payload = build_payload(_device(), {}, [], None)
    assert payload["odometer_km"] == 4180.0


def test_a_scientific_notation_odometer_is_not_read_as_a_few_metres():
    """The C8 Java-notation trap applies to a single vehicle too."""
    device = _device(distance_m=1.8979518448699847E7)
    assert build_payload(device, {}, [], None)["odometer_km"] == 18979.5


def test_the_sql_and_the_shared_distance_pattern_cannot_drift_apart():
    assert vehicle_intel.DISTANCE_PATTERN in str(vehicle_intel.POSITION_QUERY)


# --- no fabricated technical data --------------------------------------------

def test_a_device_with_no_registry_row_gets_no_vin_and_no_invented_specs():
    payload = build_payload(_device(), {}, [], None)
    assert payload["vin"] is None
    assert payload["vin_source"] is None
    assert payload["badge"] is None
    assert payload["is_incomplete"] is True
    assert payload["profile_status"] == "no_profile"
    # only the values Traccar really carries survive the null-drop
    assert payload["specs"] == {"category": "heavy"}


def test_empty_spec_fields_are_dropped_rather_than_sent_as_a_fake_na():
    registry = _registry(vin=None, make=None, model=None, year=None, fuel_type=None)
    payload = build_payload(_device(), {}, [], registry)
    assert payload["specs"] == {"category": "heavy"}
    assert payload["vin"] is None
    # a registry row exists even without a VIN, so the profile is enriched but incomplete
    assert payload["profile_status"] == "manual_enriched"
    assert payload["is_incomplete"] is False


def test_a_registry_row_supplies_the_identifiers_the_panel_prints():
    payload = build_payload(_device(), {}, [], _registry())
    assert payload["vin"] == "MR0C152Z8LJ012345"
    assert payload["vin_source"] == "vehicle_registry"
    assert payload["badge"] == {"label": "Registry profile", "class": "primary"}
    assert payload["specs"]["make"] == "Hino"
    assert payload["specs"]["year"] == 2019


def test_derived_analytics_fields_stay_null_instead_of_becoming_estimates():
    payload = build_payload(_device(), {}, [], None)
    assert payload["fdb_data"] == {"benchmark_kmpl": None}
    assert payload["gps_summary"] == {"avg_daily_km": None}
    assert payload["depreciation"] == {"labels": [], "projected": [], "actual": []}


# --- event mapping ------------------------------------------------------------

def test_an_overspeed_alarm_is_named_the_way_the_panel_expects():
    alert = build_payload(_device(), {}, [_event_row(type="alarm", alarm="overspeed")], None
                         )["recent_alerts"][0]
    assert alert["type"] == "deviceOverspeed"
    assert alert["severity"] == "warning"
    assert alert["title"] == "Overspeed"


def test_security_events_are_critical_and_routine_ones_are_info():
    payload = build_payload(_device(), {}, [
        _event_row(type="sos"),
        _event_row(type="tampering"),
        _event_row(type="geofenceExit"),
        _event_row(type="deviceStopped"),
    ], None)["recent_alerts"]
    assert [a["severity"] for a in payload] == ["critical", "critical", "info", "info"]
    assert payload[0]["title"] == "SOS alarm"


def test_an_unknown_event_type_keeps_its_own_id_as_the_title():
    alert = build_payload(_device(), {}, [_event_row(type="driverChanged")], None
                         )["recent_alerts"][0]
    assert alert["title"] == "Driver changed"


def test_alert_time_carries_the_real_offset_so_the_browser_places_it_correctly():
    raw = json.dumps(build_payload(_device(), {}, [_event_row()], None), default=str)
    assert "+05:00" in raw


def test_overspeed_count_comes_from_the_aggregate_and_defaults_to_zero():
    assert build_payload(_device(), {"overspeed": 11}, [], None)["overspeed_count"] == 11
    assert build_payload(_device(), {}, [], None)["overspeed_count"] == 0


# --- get_intel ----------------------------------------------------------------

def test_get_intel_binds_the_device_id_to_every_statement():
    calls = []

    async def execute(statement, params=None):
        calls.append(params)
        if statement is vehicle_intel.POSITION_QUERY:
            return _result(_device())
        if statement is vehicle_intel.REGISTRY_QUERY:
            return _result(None)
        if statement is vehicle_intel.EVENT_COUNTS_QUERY:
            return _result({"overspeed": 2})
        return _result(all_=[_event_row()])

    async def scenario():
        payload = await vehicle_intel.get_intel(MagicMock(execute=execute), 9229)
        assert calls[0] == {"device_id": 9229}
        assert calls[1] == {"name": "HINO-048123"}
        assert calls[2] == {"device_id": 9229}
        assert calls[3] == {"device_id": 9229, "limit": vehicle_intel.INTEL_EVENT_LIMIT}
        assert payload["odometer_km"] == 4180.0
        assert payload["overspeed_count"] == 2
        assert payload["recent_alerts"][0]["id"] == 665001
    asyncio.run(scenario())


def test_an_unknown_or_disabled_device_is_not_a_vehicle():
    session = _session(device=None, registry=None, counts={})

    async def scenario():
        assert await vehicle_intel.get_intel(session, 999999) is None
    asyncio.run(scenario())


def test_the_vehicle_facts_survive_an_unreadable_event_table():
    session = _session(_device(), None, {}, events_error=RuntimeError("permission denied"))

    async def scenario():
        payload = await vehicle_intel.get_intel(session, 9229)
        assert payload["latitude"] == 24.861
        assert payload["odometer_km"] == 4180.0
        assert payload["overspeed_count"] == 0
        assert payload["recent_alerts"] == []
    asyncio.run(scenario())


# --- routes -------------------------------------------------------------------

def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal")


@pytest.fixture
def portal_settings(monkeypatch):
    monkeypatch.setattr(settings, "admin_ui_email", ADMIN_EMAIL, raising=False)
    monkeypatch.setattr(settings, "admin_ui_password", ADMIN_PASSWORD, raising=False)
    admin_ui._tokens.clear()
    yield
    admin_ui._tokens.clear()


async def _login(client):
    login = await client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_unread_count_route_is_gated_and_reports_the_window(portal_settings):
    """`fetchAlertUnreadCount()` reads `unread`; the fleet-alerts family spells it `count`.

    C10 answered both with a constant zero. C12 replaced that stub with the real bell window, so what
    is still pinned here is the gate and the two spellings of one number.
    """
    def _unread_session(unread: int):
        async def execute(statement, params=None):
            return MagicMock(one=lambda: SimpleNamespace(window_total=unread + 1, unread=unread))
        return MagicMock(execute=execute)

    app.dependency_overrides[get_db] = lambda: _unread_session(7)

    async def scenario():
        async with _client() as client:
            assert (await client.get("/api/fleet/fdb/alerts/unread-count")).status_code == 401
            headers = await _login(client)
            response = await client.get("/api/fleet/fdb/alerts/unread-count", headers=headers)
            assert response.status_code == 200
            assert response.json() == {"unread": 7, "count": 7}
    asyncio.run(scenario())
    app.dependency_overrides.clear()


def test_intel_route_is_gated_and_404s_for_an_unknown_vehicle(portal_settings, monkeypatch):
    app.dependency_overrides[get_db] = lambda: _session(_device(), None, {"overspeed": 1},
                                                        [_event_row()])

    async def scenario():
        async with _client() as client:
            assert (await client.get("/api/v1/vehicles/9229/intel")).status_code == 401
            headers = await _login(client)
            response = await client.get("/api/v1/vehicles/9229/intel", headers=headers)
            assert response.status_code == 200
            body = response.json()
            assert body["vin"] is None and body["is_incomplete"] is True
            assert body["recent_alerts"][0]["title"] == "Vehicle moving"

            app.dependency_overrides[get_db] = lambda: _session(None, None, {})
            missing = await client.get("/api/v1/vehicles/999999/intel", headers=headers)
            assert missing.status_code == 404
    asyncio.run(scenario())
    app.dependency_overrides.clear()


def test_the_intel_route_did_not_shadow_the_live_feed(portal_settings):
    """404 = unrouted, 401 = routed-but-gated; `/vehicles/live` must still win its own path."""
    async def scenario():
        async with _client() as client:
            assert (await client.get("/api/v1/vehicles/live")).status_code == 401
            assert (await client.get("/api/v1/vehicles/abc/intel")).status_code == 401
            assert (await client.get("/api/fleet/fdb/alerts/nope")).status_code == 404
    asyncio.run(scenario())
