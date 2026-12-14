"""Jobs feed for the admin portal's Jobs tab (Phase C16).

The restored UI asks for `GET /api/v1/driver/admin/jobs` and `.../jobs/stats`; neither route
existed in this backend, so the tab logged a 404 on every open. Both are served here from
`business.job`, which already carries the columns this UI was written against (`job_number`,
`job_type`, `priority`, `status`, `scheduled_at`, `driver_ref`, `vehicle_registry_id`), so the
endpoints fill in as soon as jobs exist instead of returning a canned response forever.

Two of the table's columns are ids, and the Jobs table renders names: `driver_ref` resolves
against `business.driver.id` and `vehicle_registry_id` against `business.vehicle_registry.id`.
The table also renders a title, a route and a schedule, none of which `business.job` stores
under those names (the title lives in `notes`, the route in `business.job_route`, the schedule
in `scheduled_at`). So the list query does the joins and the aliasing that
`app/services/jobs.py::_job_payload` does for the detail modal, and answers in exactly the keys
`renderJobsTable()` reads -- otherwise every cell prints "N/A".

SELECT-only. `customer_name` / `customer_phone` are deliberately not returned: the Jobs table
renders neither, so the feed stays free of passenger PII.
"""

import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.jobs import INT_TO_PRIORITY

log = logging.getLogger(__name__)

# The KPI cards the portal reads: jobsDashboardData.kpis -> total_jobs/assigned/in_progress/
# completed/failed. Statuses are matched exactly; anything else in the table still shows up in
# `by_status` rather than being silently dropped or folded into a card it does not belong to.
KPI_STATUSES = ("assigned", "in_progress", "completed", "failed")

# `title`, `driver_name`, `vehicle_name` and `route_id` are the four names `renderJobsTable()`
# (static/script.js:11342-11350) reads. `route` is aggregated to the newest `job_route` row per
# job in a derived table rather than with a correlated subquery, so the outer statement stays a
# plain join and no per-row round trip is needed.
_LIST_BASE = """
    SELECT job.id,
           job.job_number,
           job.job_type,
           job.status,
           job.priority,
           job.description,
           job.driver_ref,
           job.device_ref,
           job.device_uniqueid,
           job.driver_uniqueid,
           job.vehicle_registry_id,
           job.shift_id,
           job.scheduled_at,
           job.started_at,
           job.completed_at,
           job.created_at,
           job.updated_at,
           COALESCE(job.notes ->> 'title', job.job_type) AS title,
           driver.name            AS driver_name,
           vehicle.registration   AS vehicle_name,
           route.route_id         AS route_id
    FROM business.job
    LEFT JOIN business.driver driver
           ON driver.id = job.driver_ref
    LEFT JOIN business.vehicle_registry vehicle
           ON vehicle.id = job.vehicle_registry_id
    LEFT JOIN (
        SELECT job_id, MAX(id) AS route_id
        FROM business.job_route
        GROUP BY job_id
    ) route
           ON route.job_id = job.id
"""


def _row_payload(row: Any) -> dict[str, Any]:
    """One list row in `renderJobsTable()`'s key names.

    Only the two renames the SQL cannot express as an alias are done here: the schedule
    (`scheduled_at` -> `scheduled_start`) and the priority, which is a SMALLINT in the table but
    a `low`/`normal`/`high`/`urgent` label in the UI -- the same mapping the detail modal uses.
    """
    job = dict(row)
    job["priority_level"] = job.get("priority")
    job["priority"] = INT_TO_PRIORITY.get(job.get("priority"))
    job["scheduled_start"] = job.get("scheduled_at")
    return job


async def list_jobs(
    db: AsyncSession, *, status: str | None = None, limit: int = 100
) -> dict[str, Any]:
    """The newest jobs, optionally filtered by one exact status value."""
    # `status` exists on `job`, `driver` and `vehicle_registry`, so the predicate has to name
    # its table once the joins are in place.
    where = "WHERE job.status = :status" if status else ""
    params: dict[str, Any] = {"limit": limit}
    if status:
        params["status"] = status

    rows = (
        await db.execute(
            text(f"{_LIST_BASE} {where} ORDER BY job.created_at DESC NULLS LAST LIMIT :limit"),
            params,
        )
    ).mappings()
    jobs = [_row_payload(row) for row in rows]

    total = (
        await db.execute(
            text(f"SELECT count(*) FROM business.job {where}"),
            {k: v for k, v in params.items() if k == "status"},
        )
    ).scalar_one()

    log.info("[JOBS] listed=%d total=%d status=%s", len(jobs), total, status or "*")
    return {"jobs": jobs, "total": total, "limit": limit, "status": status}


async def job_stats(db: AsyncSession) -> dict[str, Any]:
    """Counts per status, shaped to the KPI cards plus the full breakdown."""
    counts = {
        row.status: row.n
        for row in (
            await db.execute(
                text("""
                    SELECT status, count(*) AS n
                    FROM business.job
                    GROUP BY status
                """)
            )
        ).all()
    }
    total_jobs = sum(counts.values())
    kpis = {"total_jobs": total_jobs}
    kpis.update({key: counts.get(key, 0) for key in KPI_STATUSES})
    log.info("[JOBS] stats total=%s distinct_statuses=%s", total_jobs, len(counts))
    return {"kpis": kpis, "by_status": counts}
