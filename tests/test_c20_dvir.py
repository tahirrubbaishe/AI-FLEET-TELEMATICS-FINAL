"""Phase C20 tests for `POST /api/maintenance/dvir` (driver walk-around inspection).

No database and no network. `httpx.ASGITransport` does not run the app lifespan, so importing
`app.main` here cannot start the Traccar client or the delete sweep. Two layers are covered:

* the **route** — auth gating, string-`detail` validation, the 200 wire shape, driver scoping
  and the pass/fail fan-out (the service is monkeypatched, so no DB is needed);
* the **service** — that a failing checklist writes exactly one DVIR row *and* exactly one
  work order linked to the correct vehicle, and that a passing checklist writes no work order.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.api import maintenance as maintenance_api
from app.core.auth_utils import get_current_driver
from app.db import get_db
from app.main import app
from app.services import dvir as dvir_service
from app.services.dvir import DvirError


def _client():
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://app"
    )


def _body(**overrides):
    body = {
        "vehicle_id": 12,
        "type": "pre",
        "odometer": 45000,
        "odometer_photo": None,
        "checklist": [
            {"id": "1", "label": "Tires & Wheels", "status": "pass"},
            {"id": "2", "label": "Brakes", "status": "pass"},
        ],
        "signature_url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg==",
    }
    body.update(overrides)
    return body


def _mock_db():
    db = MagicMock()
    db.execute = AsyncMock()  # ensure_workshop_tables + the service both call this
    db.commit = AsyncMock()
    return db


@pytest.fixture
def mock_db():
    """A no-op db so a test can exercise the real auth dependency (which depends on get_db)."""
    app.dependency_overrides[get_db] = lambda: _mock_db()
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def as_driver():
    """Make the app see a signed-in driver; the returned setter swaps their id."""

    def _set(driver_id: int = 9):
        fake = MagicMock()
        fake.id = driver_id
        app.dependency_overrides[get_current_driver] = lambda: fake
        app.dependency_overrides[get_db] = lambda: _mock_db()
        return fake

    yield _set
    app.dependency_overrides.clear()


def _serve(outcome):
    """A stand-in `create_dvir` that records the kwargs it was called with."""
    captured = {}

    async def _fake(db, **kwargs):
        captured.update(kwargs)
        return outcome

    return _fake, captured


# --- gating --------------------------------------------------------------------

def test_dvir_requires_a_token(mock_db):
    async def scenario():
        async with _client() as client:
            assert (
                await client.post("/api/maintenance/dvir", json=_body())
            ).status_code == 401

    asyncio.run(scenario())


# --- 200 pass ------------------------------------------------------------------

def test_pass_records_dvir_with_no_work_order(as_driver, monkeypatch):
    as_driver(9)
    fake, captured = _serve(
        {"dvir_id": 123, "result": "pass", "work_order_id": None, "defects": []}
    )
    monkeypatch.setattr(maintenance_api, "create_dvir", fake)
    # a driver_id in the body must be ignored: the token is the only source of identity
    body = {**_body(), "driver_id": 999}

    async def scenario():
        async with _client() as client:
            response = await client.post("/api/maintenance/dvir", json=body)
            assert response.status_code == 200
            assert response.json() == {
                "success": True,
                "dvir_id": 123,
                "result": "pass",
                "work_order_id": None,
                "defects": [],
            }
            # the driver id came from the token, never the body
            assert captured["driver_id"] == 9
            # the checklist was normalised before it reached the service
            assert captured["checklist"][1] == {
                "id": "2",
                "label": "Brakes",
                "status": "pass",
                "notes": None,
            }

    asyncio.run(scenario())


# --- 200 fail ------------------------------------------------------------------

def test_fail_returns_the_work_order_id_and_defects(as_driver, monkeypatch):
    as_driver(9)
    fake, captured = _serve(
        {
            "dvir_id": 123,
            "result": "fail",
            "work_order_id": 456,
            "defects": ["Brakes"],
        }
    )
    monkeypatch.setattr(maintenance_api, "create_dvir", fake)
    body = _body(
        checklist=[
            {"id": "1", "label": "Tires & Wheels", "status": "pass"},
            {"id": "2", "label": "Brakes", "status": "fail"},
        ]
    )

    async def scenario():
        async with _client() as client:
            response = await client.post("/api/maintenance/dvir", json=body)
            assert response.status_code == 200
            payload = response.json()
            assert payload["result"] == "fail"
            assert payload["work_order_id"] == 456
            assert payload["defects"] == ["Brakes"]
            assert captured["checklist"][1]["status"] == "fail"

    asyncio.run(scenario())


# --- validation ----------------------------------------------------------------

@pytest.mark.parametrize(
    "mutation, expected_fragment",
    [
        ({"type": "flying"}, "type"),
        ({"type": None}, "type"),
        ({"odometer": None}, "odometer"),
        ({"odometer": -1}, "odometer"),
        ({"checklist": [{"id": "1", "label": "Brakes", "status": None}]}, "status"),
        ({"checklist": [{"id": "1", "label": "Brakes", "status": "maybe"}]}, "status"),
        ({"checklist": []}, "checklist"),
        ({"signature_url": None}, "signature"),
        ({"signature_url": ""}, "signature"),
    ],
)
def test_validation_failures_return_a_string_detail(
    as_driver, monkeypatch, mutation, expected_fragment
):
    as_driver(9)
    spy = AsyncMock()
    monkeypatch.setattr(maintenance_api, "create_dvir", spy)

    async def scenario():
        async with _client() as client:
            response = await client.post("/api/maintenance/dvir", json=_body(**mutation))
            assert response.status_code in (400, 422)
            detail = response.json()["detail"]
            # the mobile client shows `detail` verbatim: it must be a non-empty string
            assert isinstance(detail, str) and detail
            assert expected_fragment in detail.lower()
            # nothing was persisted for a rejected body
            spy.assert_not_awaited()

    asyncio.run(scenario())


def test_oversized_signature_is_rejected_with_413(as_driver, monkeypatch):
    as_driver(9)
    spy = AsyncMock()
    monkeypatch.setattr(maintenance_api, "create_dvir", spy)
    huge = "data:image/png;base64," + ("A" * (dvir_service.MAX_IMAGE_PAYLOAD_CHARS + 1))

    async def scenario():
        async with _client() as client:
            response = await client.post(
                "/api/maintenance/dvir", json=_body(signature_url=huge)
            )
            assert response.status_code == 413
            assert "large" in response.json()["detail"].lower()
            spy.assert_not_awaited()

    asyncio.run(scenario())


def test_service_vehicle_error_becomes_a_4xx_detail(as_driver, monkeypatch):
    as_driver(9)

    async def _raise(db, **kwargs):
        raise DvirError("No vehicle_id supplied and no active vehicle assigned to you", 400)

    monkeypatch.setattr(maintenance_api, "create_dvir", _raise)

    async def scenario():
        async with _client() as client:
            response = await client.post(
                "/api/maintenance/dvir", json=_body(vehicle_id=None)
            )
            assert response.status_code == 400
            assert "vehicle" in response.json()["detail"].lower()

    asyncio.run(scenario())


# --- service: checklist evaluation ---------------------------------------------

def test_evaluate_checklist_flags_fail_on_any_defect():
    result, defects = dvir_service.evaluate_checklist(
        [
            {"id": "1", "label": "Tires & Wheels", "status": "pass"},
            {"id": "2", "label": "Brakes", "status": "fail"},
        ]
    )
    assert result == "fail"
    assert defects == ["Brakes"]


def test_evaluate_checklist_passes_when_every_item_passes():
    result, defects = dvir_service.evaluate_checklist(
        [{"id": "1", "label": "Tires", "status": "pass"}]
    )
    assert (result, defects) == ("pass", [])


# --- service: persistence (one DVIR + zero/one work order) ---------------------


class _FakeResult:
    """The slice of the SQLAlchemy Result surface `create_dvir` touches."""

    def __init__(self, scalar_value):
        self._scalar_value = scalar_value

    def scalar(self):
        return self._scalar_value

    def scalars(self):
        outer = MagicMock()
        outer.first.return_value = None
        return outer


def _fake_db(vehicle, returned_ids):
    """A db that records every executed statement and returns canned ids in order."""
    executed = []
    state = {"i": 0}
    db = MagicMock()
    db.get = AsyncMock(return_value=vehicle)

    async def _execute(statement, params=None):
        executed.append((str(statement), params or {}))
        index = state["i"]
        state["i"] += 1
        value = returned_ids[index] if index < len(returned_ids) else index + 1
        return _FakeResult(value)

    db.execute = AsyncMock(side_effect=_execute)
    db.commit = AsyncMock()
    return db, executed


def _vehicle():
    vehicle = MagicMock()
    vehicle.id = 7
    vehicle.registration = "ABC-123"
    vehicle.traccar_device_id = 42
    return vehicle


def test_fail_writes_one_dvir_and_one_linked_work_order():
    db, executed = _fake_db(_vehicle(), [123, 456])  # dvir id, then work order id

    outcome = asyncio.run(
        dvir_service.create_dvir(
            db,
            driver_id=9,
            vehicle_id=7,
            inspection_type="pre",
            odometer=45000.0,
            odometer_photo=None,
            checklist=[{"id": "2", "label": "Brakes", "status": "fail"}],
            signature_url="data:image/png;base64,xx",
        )
    )

    assert outcome == {
        "dvir_id": 123,
        "result": "fail",
        "work_order_id": 456,
        "defects": ["Brakes"],
    }

    dvir_inserts = [(s, p) for s, p in executed if "INSERT INTO dvirs" in s]
    wo_inserts = [(s, p) for s, p in executed if "INSERT INTO work_orders" in s]
    assert len(dvir_inserts) == 1
    assert len(wo_inserts) == 1

    _, wo_params = wo_inserts[0]
    # the portal joins work_orders.vehicle_id to the registry's traccar_device_id
    assert wo_params["vehicle_id"] == 42
    # the job points back at the DVIR that raised it
    assert wo_params["dvir_id"] == 123
    assert wo_params["priority"] == "High"
    assert "Brakes" in wo_params["description"]
    assert "45000" in wo_params["description"]
    db.commit.assert_awaited_once()


def test_pass_writes_a_dvir_and_no_work_order():
    db, executed = _fake_db(_vehicle(), [123])

    outcome = asyncio.run(
        dvir_service.create_dvir(
            db,
            driver_id=9,
            vehicle_id=7,
            inspection_type="post",
            odometer=45010.0,
            odometer_photo=None,
            checklist=[{"id": "1", "label": "Tires", "status": "pass"}],
            signature_url="data:image/png;base64,xx",
        )
    )

    assert outcome["result"] == "pass"
    assert outcome["work_order_id"] is None
    assert outcome["defects"] == []
    assert [s for s, _ in executed if "INSERT INTO work_orders" in s] == []


def test_unknown_vehicle_id_is_rejected_without_writing():
    db = MagicMock()
    db.get = AsyncMock(return_value=None)
    result = MagicMock()
    result.scalars.return_value.first.return_value = None
    db.execute = AsyncMock(return_value=result)

    with pytest.raises(DvirError) as excinfo:
        asyncio.run(
            dvir_service.create_dvir(
                db,
                driver_id=9,
                vehicle_id=999,
                inspection_type="pre",
                odometer=1.0,
                odometer_photo=None,
                checklist=[{"status": "pass"}],
                signature_url="x",
            )
        )

    assert excinfo.value.status_code == 400
