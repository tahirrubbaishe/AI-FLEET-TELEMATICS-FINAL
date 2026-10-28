"""Phase C13 tests: the persisted read state's routes and the actions the portal 404s on.

No database, no network, no secret value. What is checked here is the contract of the two new actions
(both the brief's spelling and the one the restored portal actually calls), that their only durable
effect is a row in `business.alert_read`, and the summary's by-type count. The anti-join itself and the
mark-read statements are covered in `test_c12_alerts.py`.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.admin_ui import (
    _mark_alert_dealt,
    fleet_router,
    portal_alert_acknowledge,
    portal_alert_dismiss,
    portal_alerts_acknowledge,
    portal_alerts_dismiss,
)
from app.core.admin_ui import require_portal_session
from app.schemas.admin_ui import PortalAlertActionRequest
from app.services import fleet_alerts as fa

# The alert routes the portal calls, as C13 serves them. `/alerts/{id}/acknowledge` is script.js:9480
# and `/alerts/{id}/dismiss` 9500/9514; the body-based POSTs are the paths the brief names.
ALERT_ROUTES = {
    ("GET", "/alerts"), ("GET", "/alerts/summary"), ("GET", "/alerts/unread-count"),
    ("POST", "/alerts/mark-read"), ("POST", "/alerts/acknowledge"),
    ("PUT", "/alerts/{event_id}/acknowledge"), ("POST", "/alerts/dismiss"),
    ("DELETE", "/alerts/{event_id}/dismiss"),
}

# Called by the portal and not served by this backend. Listed so that a later phase cannot claim them
# as "handled" without adding them here first; the honest state is a 404 with a docstring that says so.
NOT_SERVED = ("/alerts/{event_id}/action", "/alerts/create", "/alerts/preferences",
              "/alerts/severity-context")


class _FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def all(self) -> list:
        return self._rows

    def one(self):
        return self._rows[0]

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _FakeDb:
    def __init__(self, *responses: list) -> None:
        self._responses = list(responses)
        self.statements: list[str] = []
        self.params: list = []
        self.commits = 0

    async def execute(self, statement, params=None):
        self.statements.append(str(statement))
        self.params.append(params)
        if not self._responses:
            raise AssertionError("the route ran more statements than the test supplied")
        return _FakeResult(self._responses.pop(0))

    async def commit(self) -> None:
        self.commits += 1

    def wrote_to(self, table: str) -> bool:
        return any(f"insert into {table}" in s.lower() for s in self.statements)


def _exists(event_id: int) -> list:
    return [1] if event_id > 0 else []


# ---------------------------------------------------------------- registration

def test_every_alert_route_the_portal_calls_is_registered() -> None:
    registered = {
        (",".join(sorted(route.methods)), route.path) for route in fleet_router.routes
    }
    assert ALERT_ROUTES <= registered


def test_the_new_routes_are_behind_the_portal_session() -> None:
    assert require_portal_session in [entry.dependency for entry in fleet_router.dependencies]


def test_the_four_unserved_paths_stay_unserved() -> None:
    paths = {route.path for route in fleet_router.routes}
    for path in NOT_SERVED:
        assert path not in paths


# ---------------------------------------------------------------- the action request

def test_the_action_body_is_one_event_id() -> None:
    assert PortalAlertActionRequest(alert_id=42).alert_id == 42
    with pytest.raises(ValidationError):
        PortalAlertActionRequest()
    with pytest.raises(ValidationError):
        PortalAlertActionRequest(alert_id="not an id")


# ---------------------------------------------------------------- acknowledge / dismiss

@pytest.mark.parametrize("status,route", [
    ("acknowledged", portal_alerts_acknowledge),
    ("dismissed", portal_alerts_dismiss),
])
def test_the_body_posted_shape_marks_the_event_read(status: str, route) -> None:
    db = _FakeDb(_exists(42), [SimpleNamespace(id=42)], [SimpleNamespace(alert_id=42)])
    payload = asyncio.run(route(PortalAlertActionRequest(alert_id=42), db=db))
    assert payload["status"] == status  # the brief's answer
    assert payload["alert_id"] == 42
    assert payload["marked_read"] is True
    assert db.wrote_to(fa.READ_TABLE)
    assert db.commits == 1  # `get_db` never commits; without it the action would vanish


@pytest.mark.parametrize("status,route", [
    ("acknowledged", portal_alert_acknowledge),
    ("dismissed", portal_alert_dismiss),
])
def test_the_paths_the_client_uses_do_the_same_thing(status: str, route) -> None:
    db = _FakeDb(_exists(7), [SimpleNamespace(id=7)], [SimpleNamespace(alert_id=7)])
    assert asyncio.run(route(7, db=db))["status"] == status
    assert db.wrote_to(fa.READ_TABLE)


def test_an_action_on_an_event_that_is_not_in_the_stream_is_a_404() -> None:
    # Nothing is inserted for an id Traccar does not hold: the read table would grow a row no
    # anti-join can ever reach, and every later bell poll would pay for it.
    db = _FakeDb([])
    with pytest.raises(HTTPException) as exc:
        asyncio.run(_mark_alert_dealt(db, 999_999_999, "acknowledged"))
    assert exc.value.status_code == 404
    assert db.commits == 0
    assert not db.wrote_to(fa.READ_TABLE)


def test_an_action_writes_nothing_but_the_read_table() -> None:
    db = _FakeDb(_exists(3), [SimpleNamespace(id=3)], [SimpleNamespace(alert_id=3)])
    asyncio.run(_mark_alert_dealt(db, 3, "dismissed"))
    for statement in db.statements:
        sql = statement.lower()
        if "insert" in sql:
            assert f"insert into {fa.READ_TABLE}" in sql
            assert "public." not in sql  # one statement is a pure insert; Traccar is read-only
            assert "on conflict (alert_id) do nothing" in sql


def test_repeating_an_action_does_not_write_a_second_row() -> None:
    # The service's `RETURNING alert_id` gives no row for a conflict, so a re-click is a no-op.
    db = _FakeDb(_exists(3), [SimpleNamespace(id=3)], [])
    assert asyncio.run(_mark_alert_dealt(db, 3, "acknowledged"))["marked_read"] is True


# ---------------------------------------------------------------- the summary's by-type count

def test_by_type_counts_apply_the_same_rule_as_a_page_row() -> None:
    rows = [
        SimpleNamespace(event_type="alarm", alarm="hardBraking", events=6),
        SimpleNamespace(event_type="alarm", alarm="overspeed", events=4),
        SimpleNamespace(event_type="deviceOverspeed", alarm=None, events=3),
        SimpleNamespace(event_type="deviceMoving", alarm=None, events=2),
        SimpleNamespace(event_type="alarm", alarm=None, events=1),
    ]
    counts = fa.by_type_counts(rows)
    # overspeed arrives both ways on this stream, and one portal key must carry both.
    assert counts == {"hard_braking": 6, "overspeed": 7, "device_moving": 2, "alarm": 1}
    assert list(counts) == ["overspeed", "hard_braking", "device_moving", "alarm"]


def test_by_type_counts_is_honest_when_the_window_is_empty() -> None:
    assert fa.by_type_counts([]) == {}


def test_by_type_statement_reads_the_bells_window_from_traccar_only() -> None:
    sql = str(fa.BY_TYPE_SQL).lower()
    assert "public.tc_events" in sql
    for forbidden in ("insert", "update ", "delete", "business."):
        assert forbidden not in sql
    # grouped by the same two columns the classification rule needs
    assert "group by 1, 2" in sql
