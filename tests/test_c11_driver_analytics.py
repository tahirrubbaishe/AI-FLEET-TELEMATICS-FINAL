"""Phase C11 tests: the Driver Intelligence contract, the Add Vehicle form, and the served-static
credential sweep. No database, no network, and no secret value appears in this file.
"""

import asyncio
import re
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.api.admin_ui import analytics_router
from app.schemas.admin import VehicleRegistryRequest
from app.services import driver_analytics
from app.services.driver_analytics import (
    SCORE_SQL,
    _leaderboard_row,
    _no_data,
    _registry_only_payload,
    _search_row,
    _window_start,
    build_detail,
    eco_score,
    hard_score,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Every key the Driver Intelligence panel reads off the two detail responses
# (script.js `loadDriverAnalytics()` / `loadDriverAnalyticsByName()`).
DETAIL_KEYS = (
    "driver_name",
    "driver_id",
    "vehicle_name",
    "auto_assigned",
    "eco_score",
    "last_activity",
)
DETAIL_STAT_KEYS = (
    "harsh_acceleration",
    "harsh_cornering",
    "idle_penalty",
    "idle_minutes",
)
# Every key `loadDriverLeaderboard()` and `searchDriverVehicles()` read.
LEADERBOARD_KEYS = ("rank", "name", "vehicle", "score", "brake", "accel", "corner", "trips")
SEARCH_KEYS = ("id", "name", "status", "source")

# Structural markers of the pages C11 removed. Deliberately *not* the removed values themselves:
# re-typing a credential into a test file would re-publish the leak inside the repository.
REMOVED_MARKERS = (
    "demo-creds-btn",
    "Demo Credentials Autofill Handler",
    "Demo Accounts:",
)


def _device(**overrides):
    values = {
        "id": 9229,
        "name": "TEST-123",
        "uniqueid": "864547031989275",
        "status": "online ",
        "lastupdate": datetime(2026, 10, 27, 15, 4, 12),
        "category": "heavy",
        "latitude": 24.861,
        "longitude": 67.009,
        "speed": 14.2,
        "address": "Shahrah-e-Faisal, Karachi",
        "position_attributes": '{"totalDistance":4180016.05}',
        "servertime": datetime(2026, 10, 27, 15, 4, 10),
    }
    values.update(overrides)
    return values


def _events(**overrides):
    values = {
        "brake": 0, "accel": 0, "corner": 0, "overspeed": 0,
        "stops": 0, "moves": 0, "last_event": datetime(2026, 10, 27, 12, 0, 0),
    }
    values.update(overrides)
    return values


# ------------------------------------------------------------------ scoring


def test_clean_vehicle_scores_100():
    assert hard_score(0, 0, 0) == 100


def test_braking_grace_is_two_events_not_zero():
    assert hard_score(1, 0, 0) == 100
    assert hard_score(2, 0, 0) == 100
    assert hard_score(3, 0, 0) == 100 - driver_analytics.PENALTY_BRAKING


def test_acceleration_and_cornering_weights_match_the_portal():
    assert hard_score(0, 5, 0) == 100 - 5 * driver_analytics.PENALTY_ACCELERATION
    assert hard_score(0, 0, 2) == 100 - 2 * driver_analytics.PENALTY_CORNERING


def test_score_floors_at_zero():
    assert hard_score(0, 400, 0) == 0


def test_idle_penalty_is_one_point_per_five_minutes():
    assert eco_score(0, 0, 0, 4.0) == 100
    assert eco_score(0, 0, 0, 10.0) == 98
    assert eco_score(0, 0, 0, 5000.0) == 0


def test_sql_score_expression_uses_the_same_weights():
    """The fleet-wide mean is computed in SQL, so its weights must not drift from Python's."""
    for constant in (driver_analytics.GRACE_BRAKING, driver_analytics.PENALTY_BRAKING,
                     driver_analytics.PENALTY_ACCELERATION, driver_analytics.PENALTY_CORNERING):
        assert str(constant) in SCORE_SQL


# ------------------------------------------------------------------ windows


def test_zero_day_window_is_all_time():
    assert _window_start(0) == datetime(2000, 1, 1)


def test_window_is_naive_so_it_matches_the_stored_column_type():
    since = _window_start(30)
    assert since.tzinfo is None
    elapsed = datetime.now(driver_analytics.KARACHI).replace(tzinfo=None) - since
    assert 29 < elapsed.days <= 30


# ------------------------------------------------------------------ rows


def test_search_row_offers_a_traccar_device_with_its_own_id():
    row = _search_row(9229, "TEST-123", "864547031989275", "online", "traccar")
    assert set(SEARCH_KEYS) <= set(row)
    assert row["id"] == 9229
    assert row["source"] == "traccar"


def test_registry_row_is_offered_without_an_id():
    """`id: null` is what makes the UI fall through to the by-name route instead of 404-ing."""
    row = _search_row(None, "TEST-123", None, "unknown", "fleet")
    assert row["id"] is None
    assert row["source"] == "fleet"


def test_leaderboard_row_prefers_the_bound_driver_label():
    row = _leaderboard_row(SimpleNamespace(
        deviceid=9229, brake=1, accel=2, corner=0, overspeed=3, stops=7, moves=8,
        total_events=20, last_event=datetime(2026, 10, 27, 12, 0), score=90,
        vehicle_name="TEST-123", driver_name="Tahira D", driver_id=1,
    ), rank=1)
    assert set(LEADERBOARD_KEYS) <= set(row)
    assert row["name"] == "Tahira D"
    assert row["vehicle"] == "TEST-123"
    # A stop event is the only trip count this server states; it must come from `stops`.
    assert row["trips"] == 7


def test_leaderboard_row_falls_back_to_the_vehicle_name():
    row = _leaderboard_row(SimpleNamespace(
        deviceid=5, brake=0, accel=0, corner=0, overspeed=0, stops=0, moves=0,
        total_events=1, last_event=None, score=100,
        vehicle_name="KA-01-1234", driver_name=None, driver_id=None,
    ), rank=2)
    assert row["name"] == "KA-01-1234"
    assert row["driver_id"] is None


# ------------------------------------------------------------------ detail


def test_detail_exposes_every_key_the_panel_reads():
    payload = build_detail(_device(), _events(), 0.0, 4180.0,
                           {"id": 1, "name": "Tahira D", "status": "active"},
                           days=30, source="traccar")
    assert set(DETAIL_KEYS) <= set(payload)
    assert set(DETAIL_STAT_KEYS) <= set(payload["stats"])
    assert set(("harsh_braking",)) <= set(payload["stats"])
    assert set(payload["stats"]["harsh_braking"]) == {"total", "penalized", "grace_exempted"}


def test_detail_counts_are_the_real_event_counts():
    payload = build_detail(
        _device(), _events(brake=5, accel=4, corner=2, overspeed=9, stops=3, moves=4),
        35.0, 4180.0, {"id": 1, "name": "Tahira D", "status": "active"},
        days=30, source="traccar",
    )
    stats = payload["stats"]
    assert stats["harsh_braking"] == {"total": 5, "penalized": 3, "grace_exempted": 2}
    assert stats["harsh_acceleration"] == 4
    assert stats["harsh_cornering"] == 2
    assert stats["overspeed"] == 9 and payload["overspeed_count"] == 9
    assert stats["trips"] == 3
    assert stats["idle_minutes"] == 35.0
    assert stats["idle_penalty"] == 7
    # (5-2)*4 + 4*3 + 2*4 = 32, then the 35 idle minutes cost 7 more points.
    assert payload["eco_score"] == 61


def test_unbound_device_is_reported_as_unbound_not_renamed():
    """This backend never derives a driver identity from telemetry, so the badge must stay off."""
    payload = build_detail(_device(), _events(), 0.0, None, None,
                           days=30, source="traccar")
    assert payload["driver_bound"] is False
    assert payload["auto_assigned"] is False
    assert payload["binding_source"] == driver_analytics.SOURCE_NONE
    assert payload["driver_name"] == "TEST-123"


def test_no_window_distance_is_invented():
    payload = build_detail(_device(), _events(), 0.0, 4180.0, None, days=30, source="traccar")
    assert payload["distance_km"] is None
    assert "distance_km_note" in payload
    # The cumulative figure Traccar itself reports is the only distance-shaped thing served.
    assert payload["odometer_km"] == 4180.0


def test_missing_odometer_stays_missing():
    payload = build_detail(_device(name=None), _events(), 0.0, None, None,
                           days=30, source="traccar")
    assert payload["vehicle_name"] == "Device 9229"
    assert payload["odometer_km"] is None


def test_not_found_uses_the_clients_error_state():
    payload = _no_data(9229, None, "Device not found")
    assert payload["error"] == "Device not found"
    assert payload["data_unavailable"] is True


def test_registry_only_vehicle_has_no_fabricated_score_history():
    """A vehicle with no GPS history renders an empty panel, never a 100-score-looking record."""
    payload = asyncio.run(_registry_only_payload("TEST-123", days=30))
    assert set(DETAIL_KEYS) <= set(payload)
    assert set(DETAIL_STAT_KEYS) <= set(payload["stats"])
    assert payload["has_gps_history"] is False
    assert payload["source"] == "vehicle_registry"
    assert payload["device_id"] is None
    assert payload["driver_bound"] is False and payload["auto_assigned"] is False
    assert payload["window_days"] == 30
    # Zeros everywhere except the neutral score the portal shows for an unscored vehicle.
    assert payload["stats"]["harsh_braking"] == {"total": 0, "penalized": 0, "grace_exempted": 0}
    assert payload["stats"]["harsh_acceleration"] == payload["stats"]["overspeed"] == 0
    assert payload["odometer_km"] is None and payload["distance_km"] is None
    assert payload["eco_score"] == 100


# ------------------------------------------------------------------ routing


def test_leaderboard_prefers_the_best_evidenced_vehicle_among_ties():
    """A 30-day window leaves most vehicles at 100, so the tie-break must be activity, not chance."""
    order = driver_analytics.DEVICE_AGGREGATE_QUERY.text.split("ORDER BY", 1)[1]
    assert "s.score DESC" in order and "s.total_events DESC" in order


def test_timestamps_are_stamped_with_the_zone_they_are_stored_in():
    """`new Date(...)` reads an offset-less string as browser-local; these are Karachi wall clock."""
    naive = driver_analytics._stamp(datetime(2026, 10, 27, 15, 4, 12))
    assert naive.endswith("+05:00")
    assert datetime.fromisoformat(naive).utcoffset() == driver_analytics.KARACHI.utcoffset(None)
    assert driver_analytics._stamp(None) is None
    aware = driver_analytics._stamp(
        datetime(2026, 10, 27, 15, 4, 12, tzinfo=driver_analytics.KARACHI)
    )
    assert aware == "2026-10-27T15:04:12+05:00"


def test_leaderboard_row_serialises_last_activity_as_a_stamped_string():
    row = _leaderboard_row(SimpleNamespace(
        deviceid=9229, brake=0, accel=0, corner=0, overspeed=0, stops=0, moves=0,
        total_events=3, last_event=datetime(2026, 10, 27, 15, 4, 12), score=100,
        vehicle_name="TEST-123", driver_name=None, driver_id=None,
    ), rank=1)
    assert row["last_activity"].endswith("+05:00")


def test_a_blank_registration_cannot_reach_the_registry():
    """`min_length=1` counted the spaces, so "  " was accepted and stored an unassignable row."""
    with pytest.raises(ValidationError):
        VehicleRegistryRequest(registration="   ")
    assert VehicleRegistryRequest(registration=" TEST-123 ").registration == "TEST-123"


def test_literal_driver_paths_are_declared_before_the_int_converter():
    """FastAPI matches in declaration order, so `{device_id}` last or `search` becomes a 422."""
    paths = [route.path for route in analytics_router.routes if "analytics/driver" in route.path]
    templated = [path for path in paths if "{device_id}" in path]
    assert templated and paths.index(templated[0]) == len(paths) - 1
    for literal in ("/analytics/driver/search", "/analytics/driver/leaderboard",
                    "/analytics/driver/summary/stats"):
        assert literal in paths and paths.index(literal) < paths.index(templated[0])


def test_all_five_driver_routes_the_ui_calls_are_registered():
    paths = {route.path for route in analytics_router.routes}
    assert {
        "/analytics/driver/search",
        "/analytics/driver/summary/stats",
        "/analytics/driver/leaderboard",
        "/analytics/driver/by-name/{vehicle_name}",
        "/analytics/driver/{device_id}",
    } <= paths


# ------------------------------------------------------------------ static sweep


def test_served_static_files_no_longer_carry_the_leak_markers():
    for name in ("index.html", "script.js"):
        text = (STATIC_DIR / name).read_text(encoding="utf-8", errors="replace")
        for marker in REMOVED_MARKERS:
            assert marker not in text, f"{marker} still present in {name}"


def test_no_wan_address_with_the_legacy_mysql_port_is_printed():
    """The datasource card was the only place a host:3306 pair appeared."""
    for name in ("index.html", "script.js"):
        text = (STATIC_DIR / name).read_text(encoding="utf-8", errors="replace")
        assert not re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}:3306\b", text), name


def test_cache_version_was_bumped_so_clients_refetch_the_cleaned_script():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8", errors="replace")
    served = tuple(int(part) for part in re.search(r"script\.js\?v=([\d.]+)", html).group(1).split("."))
    # C11 shipped the credential-cleaned script as 11.14; later phases keep bumping it, and the
    # only invariant is that nobody is handed the pre-cleanup cache key again.
    assert served >= (11, 14)
    assert "script.js?v=11.13" not in html


def test_add_vehicle_form_is_wired_to_the_existing_create_route():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8", errors="replace")
    js = (STATIC_DIR / "script.js").read_text(encoding="utf-8", errors="replace")
    assert 'onclick="openAddVehicleModal()"' in html
    assert "function openAddVehicleModal()" in js
    assert "async function submitAddVehicle()" in js
    assert "'/api/v1/vehicles'" in js
    # A dead session must drop the modal's submit rather than silently 401-loop.
    assert "handlePortalSessionExpired(resp)" in js


def test_add_vehicle_form_asks_only_for_what_this_deployment_holds():
    """No VIN or year field: those columns are empty everywhere, so the form must not imply them."""
    js = (STATIC_DIR / "script.js").read_text(encoding="utf-8", errors="replace")
    modal = js[js.index("function openAddVehicleModal()"):js.index("async function submitAddVehicle()")]
    assert 'id="av-registration"' in modal
    assert 'id="av-make"' in modal
    assert 'id="av-model"' in modal
    assert 'id="av-vin"' not in modal
    assert 'id="av-year"' not in modal
