"""Phase C6 tests: the admin portal login gate, its session dependency, and route wiring.

No database and no network. `httpx.ASGITransport` does not run the lifespan, so importing the
real app here cannot start the Traccar client or the delete sweep, and the service layer is
monkeypatched so these tests cover gating and shapes rather than SQL.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.core import admin_ui
from app.core.admin_ui import authenticate, require_portal_session
from app.core.auth_utils import create_access_token
from app.core.config import settings
from app.db import get_db
from app.main import app
from app.models.business import Driver
from app.models.business_vehicle import VehicleRegistry
from app.schemas.admin_ui import PortalUnassignResponse
from app.services import vehicle_registry as registry

ADMIN_EMAIL = "portal@example.test"
ADMIN_PASSWORD = "portal-test-password"


@pytest.fixture
def portal_settings(monkeypatch):
    monkeypatch.setattr(settings, "admin_ui_email", ADMIN_EMAIL, raising=False)
    monkeypatch.setattr(settings, "admin_ui_password", ADMIN_PASSWORD, raising=False)
    monkeypatch.setattr(settings, "admin_ui_name", "Portal Tester", raising=False)
    monkeypatch.setattr(settings, "jwt_secret_key", "unit-test-secret", raising=False)
    admin_ui._tokens.clear()
    yield
    admin_ui._tokens.clear()


def _status(exc_info):
    return exc_info.value.status_code


def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal")


# --- login -------------------------------------------------------------------

def test_login_issues_a_session_token(portal_settings):
    token = authenticate(ADMIN_EMAIL, ADMIN_PASSWORD)
    assert len(token) >= 32
    assert token in admin_ui._tokens


def test_login_tolerates_case_and_surrounding_space_in_the_email(portal_settings):
    authenticate(f"  {ADMIN_EMAIL.upper()} ", ADMIN_PASSWORD)


@pytest.mark.parametrize(
    "email,password",
    [(ADMIN_EMAIL, "wrong"), ("other@example.test", ADMIN_PASSWORD), ("", "")],
)
def test_every_credential_failure_looks_the_same(portal_settings, email, password):
    with pytest.raises(Exception) as exc_info:
        authenticate(email, password)
    assert _status(exc_info) == 401
    assert exc_info.value.detail == "Invalid email or password"
    assert not admin_ui._tokens


def test_login_is_disabled_when_credentials_are_unset(monkeypatch):
    monkeypatch.setattr(settings, "admin_ui_email", "", raising=False)
    monkeypatch.setattr(settings, "admin_ui_password", "", raising=False)
    with pytest.raises(Exception) as exc_info:
        authenticate("a@b.c", "x")
    assert _status(exc_info) == 503


def test_session_store_is_bounded(portal_settings, monkeypatch):
    monkeypatch.setattr(admin_ui, "MAX_SESSIONS", 3)
    issued = [authenticate(ADMIN_EMAIL, ADMIN_PASSWORD) for _ in range(5)]
    assert len(admin_ui._tokens) == 3
    assert issued[-1] in admin_ui._tokens
    assert issued[0] not in admin_ui._tokens


# --- session dependency ------------------------------------------------------

def test_dependency_accepts_an_issued_token(portal_settings):
    token = authenticate(ADMIN_EMAIL, ADMIN_PASSWORD)
    asyncio.run(require_portal_session(authorization=f"Bearer {token}"))


@pytest.mark.parametrize(
    "header", [None, "", "Token abc", "Bearer", "Bearer ", "Bearer not-issued", "bearer x"]
)
def test_dependency_rejects_missing_foreign_or_malformed_headers(portal_settings, header):
    with pytest.raises(Exception) as exc_info:
        asyncio.run(require_portal_session(authorization=header))
    assert _status(exc_info) == 401


def test_a_driver_jwt_is_not_a_portal_session(portal_settings):
    """The two authorities stay disjoint: a token signed with JWT_SECRET_KEY for a driver is
    not in the portal store, so it cannot reach the portal routes."""
    driver_token = create_access_token(7)
    with pytest.raises(Exception) as exc_info:
        asyncio.run(require_portal_session(authorization=f"Bearer {driver_token}"))
    assert _status(exc_info) == 401


def test_dependency_is_503_when_login_is_unset(monkeypatch):
    monkeypatch.setattr(settings, "admin_ui_email", "", raising=False)
    with pytest.raises(Exception) as exc_info:
        asyncio.run(require_portal_session(authorization="Bearer whatever"))
    assert _status(exc_info) == 503


# --- payload shapes ----------------------------------------------------------

def test_vehicle_json_uses_registration_as_the_portal_name_and_plate():
    vehicle = VehicleRegistry(id=9, registration="CX-2192", make="Suzuki", model="Bufallo")
    payload = registry.vehicle_json(vehicle)
    assert payload["name"] == "CX-2192"
    assert payload["plate_number"] == "CX-2192"
    assert payload["status"] == vehicle.status  # registry status, never invented as online


def test_driver_json_carries_both_the_singular_and_plural_vehicle_keys():
    driver = Driver(id=3, email="d@example.test", name="Sam", status="active")
    vehicles = [{"id": 1, "name": "CX-1"}, {"id": 2, "name": "CX-2"}]
    payload = registry.driver_json(driver, vehicles)
    assert payload["vehicle"] == vehicles[0]
    assert payload["vehicles"] == vehicles
    assert "password_hash" not in payload


def test_driver_json_names_an_unnamed_driver():
    payload = registry.driver_json(Driver(id=12, email="d@example.test"), [])
    assert payload["name"] == "Driver 12"
    assert payload["vehicle"] is None


def test_unassign_response_shape():
    assert PortalUnassignResponse(driver_id=4, closed_assignments=2).model_dump() == {
        "status": "unassigned", "driver_id": 4, "closed_assignments": 2
    }


# --- routes through the real app --------------------------------------------

def test_portal_routes_are_gated_and_shaped(portal_settings, monkeypatch):
    monkeypatch.setattr(registry, "list_drivers", AsyncMock(return_value={"items": [], "total": 0}))
    monkeypatch.setattr(registry, "list_vehicles", AsyncMock(return_value={"items": []}))
    # Phase C14 gave the picker its own Traccar-primary service call.
    monkeypatch.setattr(registry, "list_available_vehicles",
                        AsyncMock(return_value={"items": [], "total": 0}))
    monkeypatch.setattr(registry, "assign_driver_vehicle", AsyncMock(return_value={
        "assignment_id": 7, "status": "assigned", "vehicle_id": 2,
        "driver_id": 5, "ended_previous": 1, "total_vehicles": 1,
    }))
    monkeypatch.setattr(registry, "unassign_driver_vehicles", AsyncMock(return_value=1))
    monkeypatch.setattr(registry, "get_driver", AsyncMock(return_value=Driver(id=5, email="x")))
    monkeypatch.setattr(registry, "upsert_vehicle", AsyncMock(return_value=(11, True)))
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            assert (await client.get("/api/v1/drivers")).status_code == 401

            login = await client.post(
                "/api/auth/login",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                content=f"username={ADMIN_EMAIL}&password={ADMIN_PASSWORD}",
            )
            assert login.status_code == 200
            body = login.json()
            assert body["role"] == "ADMIN"
            assert body["name"] == "Portal Tester"
            assert body["access_token"] in admin_ui._tokens

            headers = {"Authorization": f"Bearer {body['access_token']}"}
            assert (await client.get("/api/v1/drivers", headers=headers)).status_code == 200
            assert registry.list_drivers.await_count == 1

            by_driver = await client.post(
                "/api/v1/drivers/5/assign", headers=headers, json={"vehicle_id": 2}
            )
            assert by_driver.status_code == 201
            assert by_driver.json()["total_vehicles"] == 1  # the modal reads this field

            # The literal /drivers/assign must win over /drivers/{driver_id}/assign.
            explicit = await client.post(
                "/api/v1/drivers/assign", headers=headers,
                json={"driver_id": 5, "vehicle_id": 2},
            )
            assert explicit.status_code == 201
            assert registry.assign_driver_vehicle.await_count == 2

            unassigned = await client.post("/api/v1/drivers/5/unassign", headers=headers)
            assert unassigned.status_code == 200
            assert unassigned.json()["closed_assignments"] == 1

            assert (await client.get("/api/v1/vehicles", headers=headers)).status_code == 200
            assert (await client.get(
                "/api/v1/drivers/vehicles/available", headers=headers
            )).status_code == 200
            assert registry.list_available_vehicles.await_count == 1

            created = await client.post(
                "/api/v1/vehicles", headers=headers, json={"registration": "CX-9999"}
            )
            assert created.status_code == 201
            assert created.json() == {"vehicle_id": 11, "registration": "CX-9999", "created": True}

            # A page_size above the cap is a 422, not a full-table read.
            assert (await client.get(
                "/api/v1/drivers?page_size=5000", headers=headers
            )).status_code == 422
    asyncio.run(scenario())
    app.dependency_overrides.clear()


def test_login_endpoint_accepts_json_and_rejects_partials(portal_settings):
    async def scenario():
        async with _client() as client:
            ok = await client.post(
                "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
            )
            assert ok.status_code == 200

            bad = await client.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": "no"})
            assert bad.status_code == 401

            malformed = await client.post(
                "/api/auth/login",
                headers={"Content-Type": "application/json"},
                content=b"{not json",
            )
            assert malformed.status_code == 400

            # The email half alone must not authenticate.
            partial = await client.post("/api/auth/login", json={"email": ADMIN_EMAIL})
            assert partial.status_code == 401

            scalar = await client.post("/api/auth/login", json=["not", "an", "object"])
            assert scalar.status_code == 400
    asyncio.run(scenario())


def test_portal_login_does_not_disable_the_driver_login_route(portal_settings):
    """The driver app's JSON contract at /api/v1/auth/login must stay intact; a portal-shaped
    form post to it is still rejected by the driver schema, not served by the portal route."""
    async def scenario():
        async with _client() as client:
            response = await client.post(
                "/api/v1/auth/login",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                content=f"username={ADMIN_EMAIL}&password={ADMIN_PASSWORD}",
            )
            assert response.status_code in (401, 422)
    asyncio.run(scenario())
