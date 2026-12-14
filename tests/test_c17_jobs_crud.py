"""Phase C17 tests for the portal Jobs CRUD routes: payload mapping, gating, response shape.

No database and no network. `httpx.ASGITransport` does not run the app lifespan, so importing
`app.main` here cannot start the Traccar client or the delete sweep. The route tests drive the
real FastAPI app with the service layer monkeypatched, which is what lets them assert the wire
contract (status codes, body shape, the `JobCreate` the route built) without a DB.
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.api import admin_ui
from app.core import admin_ui as admin_ui_core
from app.core.config import settings
from app.db import get_db
from app.main import app
from app.services import jobs

ADMIN_EMAIL = "portal@example.test"
ADMIN_PASSWORD = "portal-test-password"


# --- pure helpers --------------------------------------------------------------

def test_naive_timestamps_are_read_as_pakistan_time():
    # The create form posts `datetime-local` wall clock in PKT; the portal renders UTC.
    assert jobs.to_utc(datetime(2026, 10, 31, 14, 30)) == datetime(
        2026, 10, 31, 9, 30, tzinfo=timezone.utc
    )


def test_aware_timestamps_pass_through_as_utc():
    given = datetime(2026, 10, 31, 9, 30, tzinfo=timezone.utc)
    assert jobs.to_utc(given) == given


def test_priority_labels_straddle_the_column_default_of_3():
    assert jobs.PRIORITY_TO_INT["normal"] == 3
    assert jobs.PRIORITY_TO_INT["urgent"] < jobs.PRIORITY_TO_INT["normal"]
    assert jobs.INT_TO_PRIORITY[3] == "normal"


def test_notes_keep_the_modal_fields_that_have_no_column_and_drop_blanks():
    payload = jobs.JobCreate(
        driver_id=9,
        title="Night run",
        pickup_address="Karachi",
        delivery_address="",          # blank -> dropped
        pickup_time=datetime(2026, 10, 31, 14, 30),
        customer_notes=None,
    )
    notes = jobs._notes_payload(payload)  # noqa: SLF001 - the mapping is the unit under test

    assert notes["title"] == "Night run"
    assert notes["pickup_address"] == "Karachi"
    assert "delivery_address" not in notes
    assert "customer_notes" not in notes
    # times are normalised to UTC before they go into JSONB, matching the column-bound fields
    assert notes["pickup_time"] == "2026-10-31T09:30:00+00:00"


def test_job_numbers_increment_per_pakistan_day():
    session = AsyncMock()

    async def scenario():
        session.scalar.return_value = 41
        return await jobs._next_job_number(session)  # noqa: SLF001

    number = asyncio.run(scenario())
    today = datetime.now(jobs.PKT).strftime("%Y%m%d")
    assert number == f"JOB-{today}-0042"
    # the LIKE prefix is bound, never interpolated, and the sequence starts at position 14
    sql, params = session.scalar.await_args.args
    assert "SUBSTRING(job_number FROM 14)" in str(sql)
    assert params == {"prefix": f"JOB-{today}-%"}


def test_started_and_completed_sets_are_disjoint():
    assert jobs.STARTED_STATUSES.isdisjoint(jobs.COMPLETED_STATUSES)


# --- routes --------------------------------------------------------------------

def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal")


@pytest.fixture
def portal_settings(monkeypatch):
    monkeypatch.setattr(settings, "admin_ui_email", ADMIN_EMAIL, raising=False)
    monkeypatch.setattr(settings, "admin_ui_password", ADMIN_PASSWORD, raising=False)
    admin_ui_core._tokens.clear()
    yield
    admin_ui_core._tokens.clear()
    app.dependency_overrides.clear()


def _job(**overrides):
    row = {
        "id": 7,
        "job_number": "JOB-20261031-0001",
        "title": "Night run",
        "job_type": "delivery",
        "status": "pending",
        "priority": "normal",
        "priority_level": 3,
        "description": "fragile",
        "driver_id": 9,
        "driver_name": "Ali",
        "driver_uniqueid": "999990000000007",
        "device_id": 9257,
        "device_uniqueid": "999990000000007",
        "vehicle_registry_id": None,
        "shift_id": None,
        "route_id": None,
        "scheduled_start": None,
        "scheduled_end": None,
        "started_at": None,
        "completed_at": None,
        "created_at": None,
        "updated_at": None,
        "pickup_address": "Karachi",
        "delivery_address": "Lahore",
        "pickup_time": None,
        "delivery_time": None,
        "customer_name": "Cust",
        "customer_phone": "03001234567",
        "customer_notes": None,
        "notes": {"title": "Night run"},
        "timeline": [],
    }
    row.update(overrides)
    return row


def _create_body(**overrides):
    body = {
        "title": "Night run",
        "driver_id": 9,
        "job_type": "delivery",
        "priority": "high",
        "description": "fragile",
        "pickup_address": "Karachi",
        "delivery_address": "Lahore",
        "pickup_time": "2026-10-31T14:30",
        "delivery_time": None,
        "scheduled_start": "2026-10-31T14:30",
        "scheduled_end": None,
        "customer_name": "Cust",
        "customer_phone": "03001234567",
        "customer_notes": "call on arrival",
    }
    body.update(overrides)
    return body


async def _login(client) -> dict:
    response = await client.post(
        "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_every_jobs_write_route_is_gated_before_it_404s(portal_settings):
    async def scenario():
        async with _client() as client:
            assert (await client.post(
                "/api/v1/driver/admin/jobs/create", json=_create_body()
            )).status_code == 401
            assert (await client.get("/api/v1/driver/admin/jobs/7")).status_code == 401
            assert (await client.put(
                "/api/v1/driver/admin/jobs/7/status", json={"status": "in_progress"}
            )).status_code == 401
            assert (await client.delete("/api/v1/driver/admin/jobs/7")).status_code == 401

    asyncio.run(scenario())


def test_create_returns_201_with_the_allocated_job_number(portal_settings, monkeypatch):
    created = AsyncMock(return_value=_job())
    monkeypatch.setattr(admin_ui.jobs, "create_job", created)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            response = await client.post(
                "/api/v1/driver/admin/jobs/create", json=_create_body(), headers=headers
            )
            assert response.status_code == 201
            body = response.json()
            assert body["job_number"] == "JOB-20261031-0001"
            assert body["status"] == "pending"
            assert body["driver_name"] == "Ali"

            # the route handed the service a validated JobCreate, not the raw dict
            payload = created.await_args.args[1]
            assert payload.driver_id == 9
            assert payload.priority == "high"
            assert payload.customer_notes == "call on arrival"

    asyncio.run(scenario())


def test_create_needs_a_driver_and_rejects_an_unknown_priority(portal_settings):
    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            assert (await client.post(
                "/api/v1/driver/admin/jobs/create",
                json=_create_body(driver_id=None), headers=headers,
            )).status_code == 422
            assert (await client.post(
                "/api/v1/driver/admin/jobs/create",
                json=_create_body(priority="whenever"), headers=headers,
            )).status_code == 422

    asyncio.run(scenario())


def test_create_maps_service_refusals_to_their_status_codes(portal_settings, monkeypatch):
    async def scenario():
        async with _client() as client:
            headers = await _login(client)

            monkeypatch.setattr(
                admin_ui.jobs, "create_job",
                AsyncMock(side_effect=jobs.JobCreateError("Driver not found", 404)),
            )
            missing = await client.post(
                "/api/v1/driver/admin/jobs/create", json=_create_body(), headers=headers
            )
            assert missing.status_code == 404
            assert missing.json()["detail"] == "Driver not found"

            monkeypatch.setattr(
                admin_ui.jobs, "create_job",
                AsyncMock(side_effect=jobs.JobCreateError("no device", 409)),
            )
            assert (await client.post(
                "/api/v1/driver/admin/jobs/create", json=_create_body(), headers=headers
            )).status_code == 409

    asyncio.run(scenario())


def test_detail_route_serves_the_modal_shape_and_404s_on_a_missing_job(
    portal_settings, monkeypatch
):
    get_job = AsyncMock(return_value=_job())
    monkeypatch.setattr(admin_ui.jobs, "get_job", get_job)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            response = await client.get("/api/v1/driver/admin/jobs/7", headers=headers)
            assert response.status_code == 200
            body = response.json()
            # the exact keys openJobDetail() reads
            for key in (
                "id", "title", "job_type", "priority", "status", "driver_name", "device_id",
                "scheduled_start", "route_id", "pickup_address", "delivery_address",
                "pickup_time", "delivery_time", "customer_name", "customer_phone",
                "customer_notes", "driver_id", "timeline",
            ):
                assert key in body, key

            get_job.return_value = None
            assert (await client.get(
                "/api/v1/driver/admin/jobs/8", headers=headers
            )).status_code == 404

    asyncio.run(scenario())


def test_detail_route_is_still_shadowed_from_the_stats_literal(portal_settings, monkeypatch):
    stats = AsyncMock(return_value={"kpis": {"total_jobs": 0}, "by_status": {}})
    detail = AsyncMock(return_value=_job())
    monkeypatch.setattr(admin_ui.driver_jobs, "job_stats", stats)
    monkeypatch.setattr(admin_ui.jobs, "get_job", detail)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            assert (await client.get(
                "/api/v1/driver/admin/jobs/stats", headers=headers
            )).status_code == 200
            assert stats.await_count == 1
            assert detail.await_count == 0

    asyncio.run(scenario())


def test_detail_route_404s_when_the_job_is_gone(portal_settings, monkeypatch):
    monkeypatch.setattr(admin_ui.jobs, "get_job", AsyncMock(return_value=None))
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            assert (await client.get(
                "/api/v1/driver/admin/jobs/99", headers=headers
            )).status_code == 404

    asyncio.run(scenario())


def test_status_route_passes_the_transition_and_the_note(portal_settings, monkeypatch):
    updated = AsyncMock(return_value=_job(status="in_progress", priority="high"))
    monkeypatch.setattr(admin_ui.jobs, "update_job_status", updated)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            response = await client.put(
                "/api/v1/driver/admin/jobs/7/status",
                json={"status": "in_progress", "note": "left the yard"},
                headers=headers,
            )
            assert response.status_code == 200
            assert response.json()["status"] == "in_progress"
            assert updated.await_args.kwargs == {
                "status": "in_progress", "note": "left the yard"
            }

    asyncio.run(scenario())


def test_status_route_rejects_a_status_outside_the_allowed_set(portal_settings):
    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            assert (await client.put(
                "/api/v1/driver/admin/jobs/7/status",
                json={"status": "teleported"}, headers=headers,
            )).status_code == 422

    asyncio.run(scenario())


def test_status_route_404s_on_a_missing_job(portal_settings, monkeypatch):
    monkeypatch.setattr(admin_ui.jobs, "update_job_status", AsyncMock(return_value=None))
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            assert (await client.put(
                "/api/v1/driver/admin/jobs/99/status",
                json={"status": "completed"}, headers=headers,
            )).status_code == 404

    asyncio.run(scenario())


def test_delete_route_reports_the_removed_id_and_404s_when_absent(
    portal_settings, monkeypatch
):
    delete_job = AsyncMock(return_value=True)
    monkeypatch.setattr(admin_ui.jobs, "delete_job", delete_job)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            response = await client.delete("/api/v1/driver/admin/jobs/7", headers=headers)
            assert response.status_code == 200
            assert response.json() == {"status": "deleted", "job_id": 7}

            delete_job.return_value = False
            assert (await client.delete(
                "/api/v1/driver/admin/jobs/8", headers=headers
            )).status_code == 404

    asyncio.run(scenario())


def test_delete_route_only_shadows_the_trailing_segment(portal_settings, monkeypatch):
    """`DELETE /jobs/create` must not become the delete endpoint for an id named 'create'."""
    monkeypatch.setattr(admin_ui.jobs, "delete_job", AsyncMock(return_value=True))
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            headers = await _login(client)
            assert (await client.delete(
                "/api/v1/driver/admin/jobs/abc", headers=headers
            )).status_code == 422

    asyncio.run(scenario())
