"""Phase C8 tests for the dashboard KPI summary: the key contract `static/script.js` parses, the
freshness arithmetic behind it, event mapping, degradation and route gating. No database, no network.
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
from app.services import analytics_summary
from app.services.analytics_summary import build_payload, event_to_payload

ADMIN_EMAIL = "portal@example.test"
ADMIN_PASSWORD = "portal-test-password"

# Every kpis key the four /api/analytics/summary call sites in script.js read.
JS_READ_KEYS = (
    "total",
    "active",
    "online",
    "moving",
    "idle",
    "stationary",
    "stale",
    "offline",
    "overspeed",
    "completedToday",
    "totalDistanceKm",
)


def _fleet(**overrides):
    values = {
        "total": 3240,
        "online": 90,
        "moving": 40,
        "idle": 50,
        "offline": 3150,
        "total_distance_m": 12345678.9,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _event_counts(**overrides):
    """The aggregate dict `build_payload` consumes."""
    values = {"tamper": 0, "geofence": 0, "movement": 939, "overspeed": 3, "completed_today": 470}
    values.update(overrides)
    return values


def _aggregate_row(**overrides):
    """The same aggregate as the SQLAlchemy Row `get_summary` actually receives.

    A SimpleNamespace rather than a MagicMock because `get_summary` reads `row._mapping`, and a mock
    would answer that attribute with another mock instead of the mapping.
    """
    return SimpleNamespace(_mapping=_event_counts(**overrides))


def _drivers(total=7, active=5):
    return SimpleNamespace(total=total, active=active)


def _event_row(**overrides):
    values = {
        "id": 664553,
        "type": "deviceMoving",
        "eventtime": datetime(2026, 10, 27, 13, 25, 5),
        "alarm": None,
        "device_id": 9229,
        "vehicle": "Truck-14",
        "unique_id": "864547031989275",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _result(one=None, all_=None):
    return MagicMock(one=lambda: one, all=lambda: all_ or [])


def _session(fleet, drivers, events=None, recent_rows=(), events_error=None):
    """A stand-in AsyncSession answering by statement identity, so a test pins the SQL used."""

    async def execute(statement, params=None):
        if statement is analytics_summary.FLEET_QUERY:
            return _result(one=fleet)
        if statement is analytics_summary.DRIVERS_QUERY:
            return _result(one=drivers)
        if statement is analytics_summary.EVENT_QUERY:
            if events_error is not None:
                raise events_error
            return _result(one=_aggregate_row(**events))
        if statement is analytics_summary.RECENT_EVENTS_QUERY:
            return _result(all_=recent_rows)
        raise AssertionError("get_summary ran an unexpected statement")

    return MagicMock(execute=execute)


# --- the contract script.js parses -------------------------------------------

def test_summary_carries_every_key_the_dashboard_reads():
    payload = build_payload(_fleet(), _event_counts(), _drivers(), [_event_row()])
    for key in JS_READ_KEYS:
        assert key in payload["kpis"], key
    assert set(payload["securityStats"]) == {"tamper", "geofence", "movement"}
    assert "recent_events" in payload and "recentEvents" in payload


def test_the_flat_keys_the_phase_c8_brief_named_are_present_and_filled():
    payload = build_payload(_fleet(), _event_counts(), _drivers(), [])
    assert payload["total_vehicles"] == 3240
    assert payload["active_vehicles"] == 90
    assert payload["total_drivers"] == 7
    assert payload["active_drivers"] == 5


def test_kpis_and_flat_counts_agree_so_no_card_can_disagree_with_another():
    payload = build_payload(_fleet(), _event_counts(), _drivers(), [])
    assert payload["kpis"]["total"] == payload["total_vehicles"]
    assert payload["kpis"]["active"] == payload["active_vehicles"]


# --- the freshness arithmetic -------------------------------------------------

def test_fresh_but_not_moving_is_idle_and_a_stale_device_is_offline():
    # loadDashboardData() reads raw.idle/raw.stationary for the stopped card and raw.stale then
    # raw.offline for the offline card, so both spellings must carry the same number.
    kpis = build_payload(_fleet(), _event_counts(), _drivers(), [])["kpis"]
    assert kpis["idle"] == kpis["stationary"] == 50
    assert kpis["stale"] == kpis["offline"] == 3150


def test_offline_is_not_filed_under_idle_as_the_original_backend_did():
    # The old AnalyticsService returned idle = total - online and stale = 0, which left the portal's
    # Offline card and the donut's offline slice permanently at zero.
    kpis = build_payload(_fleet(), _event_counts(), _drivers(), [])["kpis"]
    assert kpis["stale"] != 0
    assert kpis["idle"] < kpis["stale"]


def test_the_fresh_partition_is_exact_so_the_cards_sum_to_the_fleet():
    kpis = build_payload(_fleet(), _event_counts(), _drivers(), [])["kpis"]
    assert kpis["moving"] + kpis["idle"] == kpis["active"]
    assert kpis["active"] + kpis["offline"] == kpis["total"]


def test_distance_is_reported_in_kilometres_from_the_metres_traccar_stores():
    kpis = build_payload(_fleet(), _event_counts(), _drivers(), [])["kpis"]
    assert kpis["totalDistanceKm"] == 12345.68


def test_the_distance_pattern_reads_javas_scientific_notation():
    """Regression: a `[0-9.]+` capture read 18,979,518 m as 1.9 m.

    Java's Double.toString switches to scientific notation at 1e7, which is exactly where a
    long-serving odometer lives, so the mantissa-only capture silently shrank the fleet distance
    KPI by five orders of magnitude while still looking like a plausible number.
    """
    import re

    blob = '{"totalDistance":1.8979518448699847E7,"ignition":true,"motion":false}'
    match = re.search(analytics_summary.DISTANCE_PATTERN, blob)
    assert match.group(1) == "1.8979518448699847E7"
    assert float(match.group(1)) == 18979518.448699847


def test_the_distance_pattern_reads_a_plain_number_and_skips_the_other_distance_key():
    import re

    blob = '{"distance":99.0,"totalDistance":4180016.052254603}'
    assert float(re.search(analytics_summary.DISTANCE_PATTERN, blob).group(1)) == 4180016.052254603
    assert re.search(analytics_summary.DISTANCE_PATTERN, '{"distance":99.0}') is None


def test_the_sql_and_the_tested_pattern_cannot_drift_apart():
    assert analytics_summary.DISTANCE_PATTERN in str(analytics_summary.FLEET_QUERY)


def test_a_null_aggregate_degrades_to_zero_rather_than_breaking_the_counter():
    fleet = _fleet(total=None, online=None, moving=None, idle=None, offline=None,
                   total_distance_m=None)
    kpis = build_payload(fleet, None, _drivers(total=None, active=None), [])["kpis"]
    assert kpis["total"] == 0 and kpis["active"] == 0 and kpis["offline"] == 0
    assert kpis["totalDistanceKm"] == 0.0
    assert kpis["overspeed"] == 0 and kpis["completedToday"] == 0


# --- event mapping ------------------------------------------------------------

def test_an_overspeed_alarm_event_gets_the_id_the_ui_keys_on():
    # TRACCAR_EVENT_TYPES and the eco-score both key on `deviceOverspeed`; this server emits a
    # generic `alarm` event whose attributes carry alarm=overspeed.
    assert event_to_payload(_event_row(type="alarm", alarm="overspeed"))["type"] == "deviceOverspeed"


def test_other_alarm_values_are_not_relabelled_as_overspeed():
    assert event_to_payload(_event_row(type="alarm", alarm="sos"))["type"] == "alarm"
    assert event_to_payload(_event_row(type="alarm", alarm=None))["type"] == "alarm"


def test_event_time_is_shipped_with_its_real_offset_and_a_display_string():
    payload = event_to_payload(_event_row())
    assert payload["eventTime"].isoformat() == "2026-10-27T13:25:05+05:00"
    assert payload["time"] == "2026-10-27 13:25:05"


def test_a_missing_event_time_yields_an_empty_display_string_not_none():
    payload = event_to_payload(_event_row(eventtime=None))
    assert payload["time"] == ""
    assert payload["eventTime"] is None


def test_events_carry_the_identity_the_timeline_and_notifications_render():
    # script.js reads e.vehicleName || e.vehicle, de-duplicates on latest.id and filters on e.type.
    payload = event_to_payload(_event_row())
    assert payload["vehicle"] == payload["vehicleName"] == "Truck-14"
    assert payload["id"] == 664553


# --- get_summary --------------------------------------------------------------

def test_get_summary_binds_the_thresholds_the_ui_hard_codes():
    calls = []

    async def execute(statement, params=None):
        calls.append((statement, params))
        if statement is analytics_summary.FLEET_QUERY:
            return _result(one=_fleet())
        if statement is analytics_summary.DRIVERS_QUERY:
            return _result(one=_drivers())
        if statement is analytics_summary.EVENT_QUERY:
            return _result(one=_aggregate_row())
        return _result(all_=[_event_row()])

    async def scenario():
        payload = await analytics_summary.get_summary(MagicMock(execute=execute))
        assert calls[0][1] == {"fresh_minutes": 10, "moving_knots": 2.0}
        assert calls[2][1] == {"window_hours": 24}
        assert calls[3][1] == {"limit": 10}
        assert payload["kpis"]["moving"] == 40
        assert payload["kpis"]["overspeed"] == 3
        assert payload["recent_events"][0]["id"] == 664553
    asyncio.run(scenario())


def test_vehicle_and_driver_counts_survive_an_unreadable_event_table():
    # The fleet cards must not go dark because one history aggregate on Traccar's own table failed.
    session = _session(_fleet(), _drivers(3, 2), events_error=RuntimeError("permission denied"))

    async def scenario():
        payload = await analytics_summary.get_summary(session)
        assert payload["kpis"]["total"] == 3240
        assert payload["total_drivers"] == 3
        assert payload["kpis"]["overspeed"] == 0
        assert payload["securityStats"] == {"tamper": 0, "geofence": 0, "movement": 0}
        assert payload["recent_events"] == []
    asyncio.run(scenario())


# --- route --------------------------------------------------------------------

def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal")


@pytest.fixture
def portal_settings(monkeypatch):
    monkeypatch.setattr(settings, "admin_ui_email", ADMIN_EMAIL, raising=False)
    monkeypatch.setattr(settings, "admin_ui_password", ADMIN_PASSWORD, raising=False)
    admin_ui._tokens.clear()
    yield
    admin_ui._tokens.clear()


def _stub_summary(monkeypatch):
    payload = build_payload(_fleet(), _event_counts(), _drivers(), [_event_row()])

    async def fake_get_summary(db):
        return payload

    monkeypatch.setattr(analytics_summary, "get_summary", fake_get_summary)
    app.dependency_overrides[get_db] = lambda: MagicMock()
    return payload


def test_summary_route_is_gated_then_serves_the_envelope(portal_settings, monkeypatch):
    _stub_summary(monkeypatch)

    async def scenario():
        async with _client() as client:
            assert (await client.get("/api/analytics/summary")).status_code == 401

            login = await client.post(
                "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            response = await client.get("/api/analytics/summary", headers=headers)
            assert response.status_code == 200
            body = response.json()
            assert body["kpis"]["total"] == 3240
            assert body["recent_events"][0]["vehicleName"] == "Truck-14"
    asyncio.run(scenario())
    app.dependency_overrides.clear()


def test_the_serialised_json_keeps_the_offset_and_the_kpis_object(portal_settings, monkeypatch):
    """`const raw = summaryData.kpis || summaryData` and the alert poller both depend on the wire form."""
    _stub_summary(monkeypatch)

    async def scenario():
        async with _client() as client:
            login = await client.post(
                "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            raw = (await client.get("/api/analytics/summary", headers=headers)).text
            assert isinstance(json.loads(raw)["kpis"], dict)
            assert '"eventTime":"2026-10-27T13:25:05+05:00"' in raw
            assert '"totalDistanceKm":12345.68' in raw
    asyncio.run(scenario())
    app.dependency_overrides.clear()


def test_the_new_route_did_not_shadow_the_v1_namespace(portal_settings, monkeypatch):
    """404 = unrouted, 401 = routed-but-gated; the two front ends must stay distinguishable."""
    _stub_summary(monkeypatch)

    async def scenario():
        async with _client() as client:
            assert (await client.get("/api/analytics/overview")).status_code == 404
            assert (await client.get("/api/analytics/summary")).status_code == 401
            assert (await client.get("/api/v1/vehicles/live")).status_code == 401
    asyncio.run(scenario())
    app.dependency_overrides.clear()
