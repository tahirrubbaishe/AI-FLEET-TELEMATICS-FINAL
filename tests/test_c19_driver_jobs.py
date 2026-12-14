"""Phase C19 tests for the driver-facing job routes: gating, driver scoping, response shape.

No database and no network. `httpx.ASGITransport` does not run the app lifespan, so importing
`app.main` here cannot start the Traccar client or the delete sweep. `get_current_driver` is
overridden so each test can act as a chosen driver, and the service layer is monkeypatched —
which is what lets these assert the wire contract (status codes, scoping, the `status` literal)
without a DB.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.api import driver as driver_api
from app.core.auth_utils import get_current_driver
from app.db import get_db
from app.main import app
from app.services import jobs
from tests.test_c17_jobs_crud import _job  # reuse the one job-dict fixture


def _client():
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://app"
    )


@pytest.fixture
def as_driver():
    """Make the app see a signed-in driver; the returned setter swaps their id."""

    def _set(driver_id: int = 9):
        fake = MagicMock()
        fake.id = driver_id
        app.dependency_overrides[get_current_driver] = lambda: fake
        app.dependency_overrides[get_db] = lambda: MagicMock()
        return fake

    yield _set
    app.dependency_overrides.clear()


# --- gating --------------------------------------------------------------------

def test_both_driver_job_routes_require_a_token():
    async def scenario():
        async with _client() as client:
            assert (await client.get("/api/v1/driver/jobs")).status_code == 401
            assert (
                await client.put(
                    "/api/v1/driver/jobs/7/status", json={"status": "accepted"}
                )
            ).status_code == 401

    asyncio.run(scenario())


# --- GET /jobs -----------------------------------------------------------------

def test_list_scopes_to_the_token_driver(as_driver, monkeypatch):
    as_driver(9)
    listed = AsyncMock(return_value={"jobs": [_job()], "total": 1})
    monkeypatch.setattr(driver_api, "list_jobs_for_driver", listed)

    async def scenario():
        async with _client() as client:
            response = await client.get("/api/v1/driver/jobs")
            assert response.status_code == 200
            body = response.json()
            assert body["total"] == 1
            assert body["jobs"][0]["job_number"] == "JOB-20261031-0001"
            # the driver id came from the token, not the caller
            assert listed.await_args.args[1] == 9

    asyncio.run(scenario())


def test_list_rejects_an_unknown_status_filter(as_driver):
    as_driver(9)

    async def scenario():
        async with _client() as client:
            # 'flying' is not one of the nine JobStatus literals
            assert (
                await client.get("/api/v1/driver/jobs", params={"status": "flying"})
            ).status_code == 422

    asyncio.run(scenario())


# --- PUT /jobs/{id}/status -----------------------------------------------------

def test_driver_status_update_is_scoped_and_returns_the_job(as_driver, monkeypatch):
    as_driver(9)
    updated = AsyncMock(return_value=_job(status="accepted"))
    monkeypatch.setattr(driver_api, "update_driver_job_status", updated)

    async def scenario():
        async with _client() as client:
            response = await client.put(
                "/api/v1/driver/jobs/7/status",
                json={"status": "accepted", "note": "on my way"},
            )
            assert response.status_code == 200
            assert response.json()["status"] == "accepted"
            # service got (db, job_id, driver_id, status=…, note=…)
            args, kwargs = updated.await_args
            assert args[1] == 7 and args[2] == 9
            assert kwargs["status"] == "accepted"
            assert kwargs["note"] == "on my way"

    asyncio.run(scenario())


def test_updating_someone_elses_job_answers_404_not_403(as_driver, monkeypatch):
    as_driver(9)
    # the service returns None when the job is missing OR not this driver's
    monkeypatch.setattr(
        driver_api, "update_driver_job_status", AsyncMock(return_value=None)
    )

    async def scenario():
        async with _client() as client:
            response = await client.put(
                "/api/v1/driver/jobs/7/status", json={"status": "completed"}
            )
            assert response.status_code == 404

    asyncio.run(scenario())


def test_driver_cannot_set_a_dispatcher_only_status(as_driver):
    as_driver(9)

    async def scenario():
        async with _client() as client:
            for forbidden in ("pending", "assigned", "cancelled"):
                response = await client.put(
                    "/api/v1/driver/jobs/7/status", json={"status": forbidden}
                )
                assert response.status_code == 422, forbidden

    asyncio.run(scenario())
