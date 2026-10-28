"""Phase C12 tests: the alerts contract, the classification twins, the read state, the routes.

No database, no network, no secret value. The SQL the routes run is covered live in the phase report;
what is checked here is the client contract, the vocabulary rule both halves of the service share, and
the read state the bell depends on.

Phase C13 moved that read state out of process memory and into `business.alert_read`, so the read-state
and mark-read tests below assert the table-backed statements. The new acknowledge/dismiss routes and
the summary's by-type count are covered in `test_c13_alert_actions.py`.
"""

import asyncio
import inspect
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.admin_ui import fleet_router, portal_alerts, portal_alerts_mark_read
from app.api.admin_ui import portal_alert_unread_count, portal_alerts_summary
from app.core.admin_ui import require_portal_session
from app.schemas.admin_ui import PortalAlertsMarkReadRequest
from app.services import fleet_alerts as fa

# The keys `renderAlertModalList()` / `renderAlertsPageTable()` read off each row (script.js:9367 and
# 10090), and the envelope the two list call sites read (9328 and 10040).
ALERT_ROW_KEYS = {
    "id", "vehicle", "alert_type", "severity", "title", "message", "details", "is_read",
    "created_at", "is_acknowledged", "acknowledged_by", "acknowledged_at", "action_taken",
}
LIST_ENVELOPE_KEYS = {"alerts", "total", "unread", "limit", "offset"}
SUMMARY_KEYS = {
    "total", "unread", "acknowledged", "behavior", "behavior_trend", "severity",
    "top_vehicles", "daily_trend",
}
# `by_type` is the C13 brief's "count of events by type over the last 24h", added beside the 30-day
# card keys rather than replacing them, with its own window named.
SUMMARY_KEYS |= {"by_type", "by_type_hours"}
BEHAVIOR_KEYS = {"hard_braking", "hard_acceleration", "hard_cornering", "idle", "overspeed",
                 "harsh_driving"}
TOP_VEHICLE_KEYS = {"vehicle", "total", "braking", "accel", "cornering", "speeding", "idle"}

# The query string `loadAlertModalData()` (9315) and `loadAlertsPage()` (10026) build.
ALERT_QUERY_PARAMS = {"alert_type", "severity", "vehicle", "is_read", "date_from", "date_to",
                      "limit", "offset"}

# The statement the bell's number comes from: the anti-join is the whole read-state contract.
UNREAD_STATEMENT = "count(*) FILTER (WHERE ar.alert_id IS NULL)"


def _row(**overrides) -> SimpleNamespace:
    """One page row as the two-step statement returns it: the raw event plus the read-state flag."""
    fields = {
        "total": 1,
        "id": 42,
        "eventtime": datetime(2026, 10, 28, 9, 30, 0),
        "event_type": "alarm",
        "alarm": "hardBraking",
        "geofenceid": None,
        "vehicle": "SUZUKI-ALTO-01",
        "is_read": False,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _by_type(event_type: str, alarm, events: int) -> SimpleNamespace:
    return SimpleNamespace(event_type=event_type, alarm=alarm, events=events)


class _FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def all(self) -> list:
        return self._rows

    def one(self):
        return self._rows[0]

    def scalar_one(self):
        return self._rows[0]

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _FakeDb:
    """Answers each statement in the order the service runs it, with the rows the test supplies."""

    def __init__(self, *responses: list) -> None:
        self._responses = list(responses)
        self.statements: list[str] = []
        self.params: list = []
        self.commits = 0

    async def execute(self, statement, params=None):
        self.statements.append(str(statement))
        self.params.append(params)
        if not self._responses:
            raise AssertionError("the service ran more statements than the test supplied")
        return _FakeResult(self._responses.pop(0))

    async def commit(self) -> None:
        self.commits += 1

    def wrote_to(self, table: str) -> bool:
        """Whether any statement it was asked to run writes the named table."""
        return any(f"insert into {table}" in s.lower() for s in self.statements)


# ---------------------------------------------------------------- the classification rule, twice

def test_alert_type_is_the_camel_hump_rule() -> None:
    assert fa.alert_type_for("alarm", "hardBraking") == "hard_braking"
    assert fa.alert_type_for("alarm", "fatigueDriving") == "fatigue_driving"
    assert fa.alert_type_for("deviceMoving", None) == "device_moving"
    assert fa.alert_type_for("geofenceEnter", None) == "geofence_enter"
    assert fa.alert_type_for("ignitionOn", None) == "ignition_on"
    assert fa.alert_type_for("driverChanged", None) == "driver_changed"


def test_alarm_without_a_name_is_the_fallback_bucket() -> None:
    assert fa.alert_type_for("alarm", None) == "alarm"
    assert fa.severity_for("alarm") == "info"


def test_device_overspeed_is_called_overspeed() -> None:
    # The one event whose type name is not the portal's key.
    assert fa.alert_type_for("deviceOverspeed", None) == "overspeed"


@pytest.mark.parametrize("key", sorted(set(fa.CRITICAL_TYPES + fa.WARNING_TYPES
                                           + list(fa.TYPE_LABELS))))
def test_the_sql_predicate_and_the_python_rule_agree(key: str) -> None:
    """Every portal key the SQL can filter on must classify back to itself in Python.

    The SQL side matches on `"alarm":"<camel>"` / `e.type = <camel>`; the Python side runs the camel
    hump rule. If one drifted the list and the summary would count different rows.
    """
    sql, params = fa._key_predicate(key, "t0")
    if key == "alarm":
        # The fallback bucket has no name to match, so it tests for the absence of one.
        assert params == {"alarm_open": '"alarm":"%'}
        assert "NOT LIKE :alarm_open" in sql
        return
    assert "e.type = ANY" in sql
    camel = params[f"types_t0"][0]
    assert params[f"pat_t0"] == f'%"alarm":"{camel}"%'
    assert fa.alert_type_for("alarm", camel) == key
    assert fa.alert_type_for(camel, None) == key


def test_overspeed_predicate_covers_both_spellings() -> None:
    _, params = fa._key_predicate("overspeed", "t0")
    assert set(params["types_t0"]) == {"overspeed", "deviceOverspeed"}


def test_severity_vocabulary() -> None:
    assert not set(fa.CRITICAL_TYPES) & set(fa.WARNING_TYPES)
    for key in fa.CRITICAL_TYPES:
        assert fa.severity_for(key) == "critical"
    for key in fa.WARNING_TYPES:
        assert fa.severity_for(key) == "warning"
    # The routine stream and the alarms this deployment does not classify are info, not dropped.
    for key in ("device_moving", "device_stopped", "general", "parking", "trip", "drive"):
        assert fa.severity_for(key) == "info"


def test_normalise_alert_type_only_accepts_keys_the_rule_can_name() -> None:
    assert fa.normalise_alert_type("hard_braking") == "hard_braking"
    assert fa.normalise_alert_type("  Overspeed ") == "overspeed"
    assert fa.normalise_alert_type("device_moving") == "device_moving"


def test_rejected_type_filters_are_dropped_not_interpolated() -> None:
    for candidate in ("hard-braking", "hard braking", "'; DROP TABLE", "%\"alarm\"%", "a" * 80):
        assert fa.normalise_alert_type(candidate) == ""
    clauses, joins, params = fa._scoping_clauses("", "", "")
    assert clauses.strip() == "AND TRUE"
    assert joins == ""  # the default listing pays for no anti-join it does not use
    assert params == {}


def test_filter_clauses_bind_values_and_use_only_module_slots() -> None:
    clauses, joins, params = fa._scoping_clauses("overspeed", "critical", "0")
    assert "LIKE :pat_req" in clauses
    assert "ar.alert_id IS NULL" in clauses
    assert fa.READ_TABLE in joins
    assert params["pat_req"] == '%"alarm":"overspeed"%'
    assert set(params) <= set(fa.SEVERITY_PARAMS["critical"]) | {"pat_req", "types_req"}
    assert "overspeed" not in clauses  # the value is bound, never written into the SQL


def test_read_filter_chooses_the_anti_join_arm() -> None:
    for value, arm in fa.READ_ARMS.items():
        clauses, joins, params = fa._scoping_clauses("", "", value)
        assert clauses.endswith(arm)
        assert f"LEFT JOIN {fa.READ_TABLE}" in joins
        assert params == {}  # a read state is a shape, not a value a caller supplies
    clauses, joins, _ = fa._scoping_clauses("", "", "")
    assert "alert_read" not in clauses and joins == ""


# ---------------------------------------------------------------- response shapes

def test_alert_row_carries_every_key_the_portal_reads() -> None:
    payload = fa.alert_row_to_payload(_row())
    assert set(payload) == ALERT_ROW_KEYS
    assert payload["alert_type"] == "hard_braking"
    assert payload["severity"] == "warning"
    assert payload["title"] == "Hard Braking"
    assert payload["details"] == {"event_type": "alarm", "alarm": "hardBraking"}
    assert payload["is_acknowledged"] is False
    assert payload["acknowledged_by"] is None
    assert payload["action_taken"] is None


def test_created_at_carries_the_offset_the_panel_needs() -> None:
    # `renderAlertsPageTable` runs the stamp through `new Date(...)`; a naive stamp reads as UTC.
    stamp = fa.alert_row_to_payload(_row())["created_at"]
    assert stamp.endswith("+05:00")
    assert datetime.fromisoformat(stamp).utcoffset() == timedelta(hours=5)


def test_geofence_rows_carry_their_geofence_id() -> None:
    payload = fa.alert_row_to_payload(_row(event_type="geofenceEnter", alarm=None, geofenceid=7))
    assert payload["alert_type"] == "geofence_enter"
    assert payload["details"]["geofence_id"] == 7
    assert "alarm" not in payload["details"]


def test_trend_formula_matches_the_original_card() -> None:
    assert fa._trend(30, 20) == {"this_week": 30, "last_week": 20, "change_pct": 50.0}
    assert fa._trend(0, 0) == {"this_week": 0, "last_week": 0, "change_pct": 0}
    assert fa._trend(5, 0) == {"this_week": 5, "last_week": 0, "change_pct": 100}


# ---------------------------------------------------------------- read state (persisted)

def test_no_in_memory_read_state_survives() -> None:
    """C13 moved the bell's read state into `business.alert_read`.

    A process-local dictionary is neither durable across a restart nor consistent between workers, so
    nothing may answer "has this been seen?" without asking the table.
    """
    for leftover in ("read_state", "reset_read_state", "is_marked", "mark_event_ids",
                     "mark_through_event_id", "READ_STATE_CAP", "_read_params"):
        assert not hasattr(fa, leftover), leftover


def test_the_bell_and_the_rows_read_one_fact() -> None:
    assert UNREAD_STATEMENT in str(fa.UNREAD_SQL)
    assert f"LEFT JOIN {fa.READ_TABLE} ar ON ar.alert_id = e.id" in str(fa.UNREAD_SQL)
    # the same anti-join, per row, so the count and the highlighted rows cannot disagree
    assert "ar.alert_id IS NOT NULL AS is_read" in fa.PAGE_SQL_TEMPLATE
    assert fa.READ_ARMS == {"0": "ar.alert_id IS NULL", "1": "ar.alert_id IS NOT NULL"}


def test_is_read_comes_from_the_join() -> None:
    assert fa.alert_row_to_payload(_row())["is_read"] is False
    assert fa.alert_row_to_payload(_row(is_read=True))["is_read"] is True


def test_mark_statements_write_only_the_read_table() -> None:
    for statement in (fa.MARK_READ_SQL, fa.MARK_WINDOW_SQL):
        sql = str(statement).lower()
        assert f"insert into {fa.READ_TABLE} (alert_id)" in sql
        assert "on conflict (alert_id) do nothing" in sql
        assert "insert into public." not in sql


def test_mark_read_inserts_the_real_ids_and_commits() -> None:
    db = _FakeDb([_row(id=5)], [SimpleNamespace(alert_id=5)])
    assert asyncio.run(fa.mark_read_event_ids(db, [5, 999_999_999])) == (1, 1)
    assert db.params[0]["ids"] == [5, 999_999_999]  # existence is checked before anything is stored
    assert db.params[1]["ids"] == [5]
    assert db.commits == 1  # `get_db` never commits; a write that is not committed is lost


def test_a_duplicate_mark_writes_nothing_new() -> None:
    # `ON CONFLICT DO NOTHING ... RETURNING` gives back no row for an id already recorded, so the
    # count the route reports is the number of rows the table actually grew by.
    db = _FakeDb([_row(id=5)], [])
    assert asyncio.run(fa.mark_read_event_ids(db, [5])) == (0, 0)
    assert db.commits == 1


def test_mark_read_of_only_unknown_ids_writes_nothing() -> None:
    db = _FakeDb([])
    assert asyncio.run(fa.mark_read_event_ids(db, [999_999_999])) == (0, 1)
    assert db.statements == [str(fa.EXISTING_EVENT_IDS_SQL)]
    assert db.commits == 0


def test_mark_all_read_is_the_bells_window_not_the_whole_stream() -> None:
    db = _FakeDb([SimpleNamespace(alert_id=1), SimpleNamespace(alert_id=2)])
    assert asyncio.run(fa.mark_all_read(db)) == 2
    params = db.params[0]
    assert params["until"] - params["since"] == timedelta(hours=fa.UNREAD_WINDOW_HOURS)
    assert "ar.alert_id IS NULL" in db.statements[0]  # a second click inserts nothing
    assert db.wrote_to(fa.READ_TABLE) and db.commits == 1


def test_mark_event_read_is_the_durable_half_of_acknowledge_and_dismiss() -> None:
    db = _FakeDb([1], [_row(id=7)], [SimpleNamespace(alert_id=7)])
    assert asyncio.run(fa.mark_event_read(db, 7)) is True
    assert db.wrote_to(fa.READ_TABLE)

    db = _FakeDb([])
    assert asyncio.run(fa.mark_event_read(db, 8)) is False
    assert db.commits == 0  # no such event: there is nothing to record


# ---------------------------------------------------------------- windows

def test_default_window_is_the_bell_window() -> None:
    since, until = fa._window(None, None)
    assert (until - since) == timedelta(hours=fa.UNREAD_WINDOW_HOURS)


def test_date_filters_are_clamped_to_the_floor() -> None:
    since, until = fa._window("2000-01-01", None)
    assert (until - since) == timedelta(days=fa.MAX_WINDOW_DAYS)


def test_bad_date_filters_are_rejected() -> None:
    with pytest.raises(ValueError):
        fa._window("28-10-2026", None)
    with pytest.raises(ValueError):
        fa._window("2026-10-20", "2026-10-01")


def test_read_filter_vocabulary() -> None:
    assert fa._read_filter("0") == "0"
    assert fa._read_filter("true") == "1"
    assert fa._read_filter("anything else") == ""


# ---------------------------------------------------------------- routes

def test_the_four_routes_the_ui_calls_are_registered() -> None:
    registered = {
        (",".join(sorted(route.methods)), route.path) for route in fleet_router.routes
    }
    assert {
        ("GET", "/alerts"), ("GET", "/alerts/summary"),
        ("GET", "/alerts/unread-count"), ("POST", "/alerts/mark-read"),
    } <= registered


def test_every_fleet_route_is_behind_the_portal_session() -> None:
    gates = [entry.dependency for entry in fleet_router.dependencies]
    assert require_portal_session in gates


def test_the_list_route_accepts_the_parameters_the_client_sends() -> None:
    assert set(inspect.signature(portal_alerts).parameters) == ALERT_QUERY_PARAMS | {"db"}


def test_list_route_returns_the_envelope_and_uses_the_window_count() -> None:
    db = _FakeDb(
        [_row(), _row(id=43, alarm="hardAcceleration", is_read=True)],
        [SimpleNamespace(window_total=2, unread=1)],
    )
    payload = asyncio.run(fa.list_alerts(db, limit=50, offset=0))
    assert set(payload) == LIST_ENVELOPE_KEYS
    assert payload["total"] == 1  # `count(*) OVER ()` from the page row
    assert payload["unread"] == 1
    assert [a["alert_type"] for a in payload["alerts"]] == ["hard_braking", "hard_acceleration"]
    assert [a["is_read"] for a in payload["alerts"]] == [False, True]
    assert db.commits == 0  # reading the list never writes


def test_list_route_counts_separately_when_the_page_is_empty() -> None:
    db = _FakeDb([], [SimpleNamespace(total=9_999)], [SimpleNamespace(window_total=9, unread=9)])
    payload = asyncio.run(fa.list_alerts(db, limit=50, offset=100_000))
    assert payload["total"] == 9_999
    assert payload["alerts"] == []
    assert UNREAD_STATEMENT in db.statements[-1]  # the bell's number always comes from the anti-join


def test_list_route_rejects_an_inverted_date_range() -> None:
    with pytest.raises(HTTPException) as exc:
        asyncio.run(portal_alerts(db=_FakeDb(), date_from="2026-10-20", date_to="2026-10-01"))
    assert exc.value.status_code == 400


def test_unread_count_route_answers_both_spellings() -> None:
    db = _FakeDb([SimpleNamespace(window_total=120, unread=7)])
    assert asyncio.run(portal_alert_unread_count(db=db)) == {"unread": 7, "count": 7}
    assert db.commits == 0


def test_mark_all_read_records_the_window_in_the_table() -> None:
    db = _FakeDb([SimpleNamespace(alert_id=1), SimpleNamespace(alert_id=2)])
    answer = asyncio.run(portal_alerts_mark_read(PortalAlertsMarkReadRequest(all=True), db=db))
    assert answer == {"status": "ok", "message": "All alerts marked as read"}
    assert db.wrote_to(fa.READ_TABLE)
    assert db.commits == 1


def test_mark_read_ignores_ids_that_are_not_events() -> None:
    db = _FakeDb([_row(id=5)], [SimpleNamespace(alert_id=5)])
    answer = asyncio.run(portal_alerts_mark_read(
        PortalAlertsMarkReadRequest(alert_ids=[5, 999_999_999]), db=db
    ))
    assert answer == {"status": "ok", "message": "1 alerts marked as read"}
    assert db.params[1]["ids"] == [5]  # the junk id never reaches the table


def test_mark_read_without_a_body_does_nothing() -> None:
    assert asyncio.run(portal_alerts_mark_read(
        PortalAlertsMarkReadRequest(), db=_FakeDb()
    )) == {"status": "ok", "message": "No alerts to mark"}


def test_mark_read_caps_the_ids_per_call() -> None:
    with pytest.raises(HTTPException) as exc:
        asyncio.run(portal_alerts_mark_read(
            PortalAlertsMarkReadRequest(
                alert_ids=list(range(1, fa.MAX_MARKED_IDS_PER_CALL + 2))
            ),
            db=_FakeDb(),
        ))
    assert exc.value.status_code == 400


def test_summary_route_shape_is_the_cards_contract() -> None:
    aggregate = SimpleNamespace(
        total=1_000, braking=8, braking_previous=4, acceleration=10, acceleration_previous=20,
        cornering=5, cornering_previous=5, overspeed=6, overspeed_previous=0, harsh=29,
        harsh_previous=29, critical=3, warning=40,
    )
    top = SimpleNamespace(vehicle="SUZUKI-ALTO-01", total=4, braking=1, accel=2, cornering=0,
                          speeding=1)
    daily = SimpleNamespace(day="2026-10-27", events=3_000)
    db = _FakeDb(
        [aggregate], [top], [daily],
        [_by_type("alarm", "hardBraking", 6), _by_type("deviceOverspeed", None, 4),
         _by_type("deviceMoving", None, 2)],
        [SimpleNamespace(window_total=100, unread=100)],
    )
    summary = asyncio.run(portal_alerts_summary(db=db))
    assert SUMMARY_KEYS <= set(summary)
    assert set(summary["behavior"]) == BEHAVIOR_KEYS
    assert set(summary["behavior_trend"]) == BEHAVIOR_KEYS
    assert set(summary["top_vehicles"][0]) == TOP_VEHICLE_KEYS
    assert summary["severity"] == {"critical": 3, "warning": 40, "info": 957}
    assert summary["behavior_trend"]["hard_braking"] == {
        "this_week": 8, "last_week": 4, "change_pct": 100.0,
    }
    assert summary["behavior_trend"]["overspeed"]["change_pct"] == 100
    assert summary["behavior"]["idle"] == 0  # no idle events exist on this deployment
    assert summary["top_vehicles"][0]["total"] == summary["top_vehicles"][0]["braking"] + \
        summary["top_vehicles"][0]["accel"] + summary["top_vehicles"][0]["cornering"] + \
        summary["top_vehicles"][0]["speeding"]
    assert summary["daily_trend"] == [{"date": "2026-10-27", "count": 3_000}]
    # C13: the brief's 24-hour by-type count, labelled with its own window.
    assert summary["by_type"] == {"hard_braking": 6, "overspeed": 4, "device_moving": 2}
    assert summary["by_type_hours"] == fa.UNREAD_WINDOW_HOURS
    assert db.commits == 0  # the dashboard is a read


def test_traccar_storage_is_never_written_to() -> None:
    """Every read statement targets Traccar's tables; the only INSERTs land in `business.alert_read`."""
    read_statements = [fa.SUMMARY_STATEMENT, fa.TOP_VEHICLES_STATEMENT, fa.DAILY_TREND_SQL,
                       fa.BY_TYPE_SQL, fa.UNREAD_SQL, fa.PAGE_SQL_TEMPLATE,
                       fa.COUNT_SQL_TEMPLATE, fa.EVENT_EXISTS_SQL, fa.EXISTING_EVENT_IDS_SQL]
    joined = " ".join(str(s).lower() for s in read_statements)
    for forbidden in ("insert", "update ", "delete", "truncate", "drop", "alter", "create"):
        assert forbidden not in joined
