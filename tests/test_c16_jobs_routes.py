"""Phase C16 tests for the portal Jobs routes: SQL shape, KPI mapping, PII exclusion, gating.

No database and no network. `httpx.ASGITransport` does not run the app lifespan, so importing
`app.main` here cannot start the Traccar client or the delete sweep.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.core import admin_ui
from app.core.config import settings
from app.db import get_db
from app.main import app
from app.services import driver_jobs

ADMIN_EMAIL = "portal@example.test"
ADMIN_PASSWORD = "portal-test-password"


def _result(scalar=None, rows=(), mappings=()):
    out = MagicMock()
    out.scalar_one.return_value = scalar
    out.all.return_value = rows
    out.mappings.return_value = mappings
    return out


class FakeDB:
    """Dispatch on statement text so each test can assert which SQL really ran."""

    def __init__(self, *, list_rows=(), total=0, status_counts=()):
        self.queries: list[tuple[str, dict]] = []
        self._list_rows = list_rows
        self._total = total
        self._status_counts = status_counts

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.queries.append((sql, params or {}))
        if "GROUP BY status" in sql:
            return _result(rows=[SimpleNamespace(status=s, n=n) for s, n in self._status_counts])
        if sql.lstrip().upper().startswith("SELECT COUNT(*)"):
            return _result(scalar=self._total)
        return _result(mappings=[dict(row) for row in self._list_rows])

    def sql_for(self, fragment):
        return next((sql for sql, _ in self.queries if fragment in sql), "")


def _job(**overrides):
    row = {
        "id": 1,
        "job_number": "JOB-0001",
        "job_type": "delivery",
        "status": "assigned",
        "priority": 2,
        "description": "night run",
        "driver_ref": 9,
        "device_uniqueid": "864547031989275",
        "driver_uniqueid": "IMEI-9",
        "vehicle_registry_id": 18,
        "shift_id": 11,
        "scheduled_at": None,
        "started_at": None,
        "completed_at": None,
        "created_at": None,
        "updated_at": None,
        # The four aliases the joins in `_LIST_BASE` produce, i.e. what the DB returns for a row
        # that has a title in `notes` and resolvable `driver_ref` / `vehicle_registry_id`.
        "title": "Night run to Lahore",
        "driver_name": "Tahira D",
        "vehicle_name": "LEB-1234",
        "route_id": 77,
    }
    row.update(overrides)
    return row


# --- service -------------------------------------------------------------------

def test_list_jobs_selects_only_the_columns_the_ui_renders():
    db = FakeDB()
    payload = asyncio.run(driver_jobs.list_jobs(db))

    sql = db.sql_for("FROM business.job")
    assert "ORDER BY job.created_at DESC NULLS LAST" in sql
    assert "LIMIT :limit" in sql
    # customer_name / customer_phone exist in the table but the Jobs table renders neither.
    assert "customer_name" not in sql
    assert "customer_phone" not in sql
    assert payload == {"jobs": [], "total": 0, "limit": 100, "status": None}


def test_list_sql_joins_the_sources_the_ui_renders_names_from():
    """`renderJobsTable()` renders names, a title and a route, none of which `business.job`
    holds under those names -- so the four aliases have to come from the joins."""
    db = FakeDB()
    asyncio.run(driver_jobs.list_jobs(db))

    sql = db.sql_for("FROM business.job")
    assert "LEFT JOIN business.driver driver" in sql
    assert "ON driver.id = job.driver_ref" in sql
    assert "LEFT JOIN business.vehicle_registry vehicle" in sql
    assert "ON vehicle.id = job.vehicle_registry_id" in sql
    assert "FROM business.job_route" in sql
    assert "job.notes ->> 'title'" in sql


def test_no_status_means_no_where_clause_but_a_status_is_bound_not_interpolated():
    unfiltered = FakeDB()
    asyncio.run(driver_jobs.list_jobs(unfiltered))
    assert "WHERE" not in unfiltered.sql_for("ORDER BY")

    filtered = FakeDB()
    asyncio.run(driver_jobs.list_jobs(filtered, status="in_progress", limit=25))
    sql = filtered.sql_for("ORDER BY")
    assert "WHERE job.status = :status" in sql
    assert "in_progress" not in sql  # never spelled into the SQL text
    assert dict(filtered.queries)[sql] == {"limit": 25, "status": "in_progress"}


def test_rows_pass_through_with_their_real_field_names():
    db = FakeDB(list_rows=[_job()], total=1)
    payload = asyncio.run(driver_jobs.list_jobs(db, status="assigned"))
    job = payload["jobs"][0]

    assert payload["total"] == 1
    assert job["job_number"] == "JOB-0001"
    assert job["vehicle_registry_id"] == 18
    # The keys the Jobs table reads; without them every cell printed "N/A".
    assert job["title"] == "Night run to Lahore"
    assert job["driver_name"] == "Tahira D"
    assert job["vehicle_name"] == "LEB-1234"
    assert job["route_id"] == 77


def test_priority_and_schedule_are_aliased_to_the_keys_the_ui_reads():
    db = FakeDB(list_rows=[_job(priority=1)])
    job = asyncio.run(driver_jobs.list_jobs(db))["jobs"][0]

    assert job["priority"] == "urgent"  # the SMALLINT 1, as the detail modal reports it
    assert job["priority_level"] == 1
    assert "scheduled_start" in job  # the key convertUTCToPKT() is called with


def test_kpis_use_exact_status_matches_and_unlisted_statuses_stay_visible():
    db = FakeDB(
        status_counts=(
            ("assigned", 4),
            ("in_progress", 2),
            ("completed", 9),
            ("cancelled", 1),
        )
    )
    payload = asyncio.run(driver_jobs.job_stats(db))

    assert payload["kpis"] == {
        "total_jobs": 16,
        "assigned": 4,
        "in_progress": 2,
        "completed": 9,
        "failed": 0,
    }
    # `cancelled` is not one of the four cards, so it is reported rather than dropped or merged.
    assert payload["by_status"] == {
        "assigned": 4,
        "in_progress": 2,
        "completed": 9,
        "cancelled": 1,
    }


def test_empty_jobs_table_reports_zeros_not_missing_cards():
    payload = asyncio.run(driver_jobs.job_stats(FakeDB()))
    assert set(payload["kpis"]) == {
        "total_jobs",
        "assigned",
        "in_progress",
        "completed",
        "failed",
    }
    assert all(v == 0 for v in payload["kpis"].values())


# --- routes --------------------------------------------------------------------

def _client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal")


@pytest.fixture
def portal_settings(monkeypatch):
    monkeypatch.setattr(settings, "admin_ui_email", ADMIN_EMAIL, raising=False)
    monkeypatch.setattr(settings, "admin_ui_password", ADMIN_PASSWORD, raising=False)
    admin_ui._tokens.clear()
    yield
    admin_ui._tokens.clear()
    app.dependency_overrides.clear()


def test_jobs_routes_were_404_then_are_gated_and_served(portal_settings, monkeypatch):
    listed = AsyncMock(return_value={"jobs": [], "total": 0, "limit": 100, "status": None})
    stats = AsyncMock(return_value={"kpis": {"total_jobs": 0}, "by_status": {}})
    monkeypatch.setattr(driver_jobs, "list_jobs", listed)
    monkeypatch.setattr(driver_jobs, "job_stats", stats)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            # No session: the portal session gate answers, not a 404.
            assert (await client.get("/api/v1/driver/admin/jobs")).status_code == 401
            assert (await client.get("/api/v1/driver/admin/jobs/stats")).status_code == 401

            login = await client.post(
                "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            response = await client.get("/api/v1/driver/admin/jobs?limit=100", headers=headers)
            assert response.status_code == 200
            assert response.json()["jobs"] == []

            by_status = await client.get(
                "/api/v1/driver/admin/jobs?status=assigned&limit=100", headers=headers
            )
            assert by_status.status_code == 200
            assert listed.await_args.kwargs == {"status": "assigned", "limit": 100}

            cards = await client.get("/api/v1/driver/admin/jobs/stats", headers=headers)
            assert cards.status_code == 200
            assert cards.json()["kpis"]["total_jobs"] == 0
            assert stats.await_count == 1

    asyncio.run(scenario())


def test_jobs_limit_is_bounded_and_stats_is_not_shadowed_by_the_list_route(
    portal_settings, monkeypatch
):
    listed = AsyncMock(return_value={"jobs": [], "total": 0, "limit": 100, "status": None})
    stats = AsyncMock(return_value={"kpis": {"total_jobs": 0}, "by_status": {}})
    monkeypatch.setattr(driver_jobs, "list_jobs", listed)
    monkeypatch.setattr(driver_jobs, "job_stats", stats)
    app.dependency_overrides[get_db] = lambda: MagicMock()

    async def scenario():
        async with _client() as client:
            login = await client.post(
                "/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            assert (await client.get(
                "/api/v1/driver/admin/jobs?limit=99999", headers=headers
            )).status_code == 422
            assert stats.await_count == 0

    asyncio.run(scenario())
