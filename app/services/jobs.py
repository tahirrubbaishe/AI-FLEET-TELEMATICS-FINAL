"""Create / read / update-status / delete for `business.job` (Phase C17).

Until now the portal could only GET jobs (`app/services/driver_jobs.py`); the create form,
the View button and the missing status/delete actions all hit 404s. This module is the write
half, mounted on the same `jobs_router` behind the same `require_portal_session` gate.

Field mapping is the interesting part, because the create modal collects more than the table
holds:

| modal field | destination |
|---|---|
| `driver_id` | `driver_ref` (+ `driver_uniqueid`, `device_uniqueid`, `device_ref` read off the driver) |
| `job_type`, `description`, `customer_name`, `customer_phone` | same-named columns |
| `priority` (`low`/`normal`/`high`/`urgent`) | `priority` SMALLINT (1 = urgent … 4 = low; column default 3) |
| `scheduled_start` | `scheduled_at` |
| `title`, `pickup_address`, `delivery_address`, `pickup_time`, `delivery_time`, `scheduled_end`, `customer_notes` | `notes` JSONB (there is no column for them; they are kept, not dropped) |

Timestamps: the form posts `datetime-local` wall-clock strings with no offset. The portal
renders every timestamp through `convertUTCToPKT` (script.js:10), i.e. it expects **UTC** from
the server, so a naive value is read as Asia/Karachi (UTC+5) and stored as UTC.

A create can fail for reasons the caller must distinguish (missing driver vs. a job number
that never came out unique), so `JobCreateError` carries the status code the router should
answer with and this module stays free of FastAPI imports.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.business import Driver
from app.models.business_job import Job, JobNote, JobRoute, JobTimeline
from app.models.business_vehicle import DriverVehicleAssignment
from app.schemas.job import JobCreate

log = logging.getLogger(__name__)


class JobCreateError(Exception):
    """A create the caller can act on, carrying the HTTP status the router should use."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


PKT = timezone(timedelta(hours=5))

# The label -> SMALLINT mapping. The column default is 3, so `normal` is 3 and the labels the
# form offers fan out either side of it.
PRIORITY_TO_INT = {"urgent": 1, "high": 2, "normal": 3, "low": 4}
INT_TO_PRIORITY = {value: label for label, value in PRIORITY_TO_INT.items()}

# Statuses that mean the driver has begun the job, and the one that closes it.
STARTED_STATUSES = frozenset({"accepted", "in_progress", "arrived"})
COMPLETED_STATUSES = frozenset({"completed"})

JOB_NUMBER_ATTEMPTS = 5

# 'JOB-' (4) + 'YYYYMMDD' (8) + '-' (1) = 13, so the daily sequence starts at position 14.
# The regex guard keeps a malformed legacy value from blowing up the CAST.
JOB_NUMBER_QUERY = text("""
    SELECT COALESCE(MAX(CAST(SUBSTRING(job_number FROM 14) AS INTEGER)), 0)
    FROM business.job
    WHERE job_number LIKE :prefix
      AND SUBSTRING(job_number FROM 14) ~ '^[0-9]+$'
""")


def to_utc(value: datetime | None) -> datetime | None:
    """Read a naive timestamp as Asia/Karachi, since that is the clock the form uses."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=PKT).astimezone(timezone.utc)
    return value.astimezone(timezone.utc)


async def _next_job_number(db: AsyncSession) -> str:
    """`JOB-YYYYMMDD-0001`, one sequence per day (the day is the PKT day the portal shows)."""
    prefix = f"JOB-{datetime.now(PKT):%Y%m%d}-"
    last = await db.scalar(JOB_NUMBER_QUERY, {"prefix": f"{prefix}%"})
    return f"{prefix}{int(last or 0) + 1:04d}"


async def _active_vehicle_id(db: AsyncSession, driver_id: int) -> int | None:
    """The vehicle the driver is currently assigned, so a job is linked to what they drive."""
    return await db.scalar(
        select(DriverVehicleAssignment.vehicle_id)
        .where(
            DriverVehicleAssignment.driver_id == driver_id,
            DriverVehicleAssignment.status == "active",
        )
        .order_by(DriverVehicleAssignment.assigned_at.desc())
        .limit(1)
    )


def _notes_payload(payload: JobCreate) -> dict[str, Any] | None:
    """The modal fields with no column of their own, kept together in `notes`."""
    candidate = {
        "title": payload.title,
        "pickup_address": payload.pickup_address,
        "delivery_address": payload.delivery_address,
        "pickup_time": _iso(to_utc(payload.pickup_time)),
        "delivery_time": _iso(to_utc(payload.delivery_time)),
        "scheduled_end": _iso(to_utc(payload.scheduled_end)),
        "customer_notes": payload.customer_notes,
    }
    kept = {k: v for k, v in candidate.items() if v not in (None, "")}
    return kept or None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


async def create_job(db: AsyncSession, payload: JobCreate) -> dict[str, Any]:
    """Insert one job, allocating a unique `job_number` and seeding its timeline.

    Raises `JobCreateError` (404) for an unknown driver, (409) for a driver with no device —
    a job is device-scoped and `device_uniqueid` is NOT NULL — and (503) if the daily number
    cannot be made unique after a few attempts.
    """
    driver = await db.get(Driver, payload.driver_id)
    if driver is None:
        raise JobCreateError("Driver not found", 404)
    if not driver.device_uniqueid:
        raise JobCreateError(
            "Driver has no GPS device assigned; a job is device-scoped", 409
        )

    vehicle_id = payload.vehicle_id
    if vehicle_id is None:
        vehicle_id = await _active_vehicle_id(db, driver.id)

    priority = PRIORITY_TO_INT[payload.priority]
    scheduled_at = to_utc(payload.scheduled_start) or to_utc(payload.pickup_time)
    notes = _notes_payload(payload)

    last_error: Exception | None = None
    for attempt in range(1, JOB_NUMBER_ATTEMPTS + 1):
        job = Job(
            job_number=await _next_job_number(db),
            device_ref=driver.traccar_device_id,
            device_uniqueid=driver.device_uniqueid,
            driver_ref=driver.id,
            driver_uniqueid=driver.device_uniqueid,
            shift_id=payload.shift_id,
            vehicle_registry_id=vehicle_id,
            job_type=payload.job_type,
            status="pending",
            priority=priority,
            description=payload.description,
            customer_name=payload.customer_name,
            customer_phone=payload.customer_phone,
            scheduled_at=scheduled_at,
            notes=notes,
        )
        db.add(job)
        try:
            await db.flush()
            db.add(
                JobTimeline(
                    job_id=job.id,
                    event_type="created",
                    event_data={"from_status": None, "to_status": job.status},
                )
            )
            await db.commit()
            await db.refresh(job)
            log.info(
                "[JOBS] created id=%s number=%s driver_ref=%s attempts=%s",
                job.id, job.job_number, driver.id, attempt,
            )
            return await get_job(db, job.id)  # type: ignore[return-value]
        except IntegrityError as exc:
            # Only a duplicate job_number can land here (the driver FK is checked above), so the
            # number is re-derived. Anything else still surfaces to the caller.
            await db.rollback()
            last_error = exc
            log.warning("[JOBS] job_number collision attempt=%s", attempt)

    raise JobCreateError("Could not allocate a unique job number", 503) from last_error


def _timeline_entry(row: JobTimeline) -> dict[str, Any]:
    data = row.event_data or {}
    return {
        "created_at": row.created_at,
        "from_status": data.get("from_status"),
        "to_status": data.get("to_status"),
        "note": data.get("note"),
    }


async def _job_payload(db: AsyncSession, job: Job) -> dict[str, Any]:
    """One job in the detail modal's shape, with its driver name, route and timeline.

    Takes an already-loaded row so a list can reuse it without re-reading `business.job`.
    """
    job_id = job.id
    driver_name: str | None = None
    if job.driver_ref is not None:
        driver = await db.get(Driver, job.driver_ref)
        driver_name = driver.name if driver is not None else None

    route_id = await db.scalar(
        select(JobRoute.id)
        .where(JobRoute.job_id == job_id)
        .order_by(JobRoute.id.desc())
        .limit(1)
    )

    timeline_rows = (
        await db.execute(
            select(JobTimeline)
            .where(JobTimeline.job_id == job_id)
            .order_by(JobTimeline.created_at, JobTimeline.id)
        )
    ).scalars().all()

    notes = job.notes or {}
    return {
        "id": job.id,
        "job_number": job.job_number,
        "title": notes.get("title"),
        "job_type": job.job_type,
        "status": job.status,
        "priority": INT_TO_PRIORITY.get(job.priority) if job.priority is not None else None,
        "priority_level": job.priority,
        "description": job.description,
        "driver_id": job.driver_ref,
        "driver_name": driver_name,
        "driver_uniqueid": job.driver_uniqueid,
        "device_id": job.device_ref,
        "device_uniqueid": job.device_uniqueid,
        "vehicle_registry_id": job.vehicle_registry_id,
        "shift_id": job.shift_id,
        "route_id": route_id,
        "scheduled_start": job.scheduled_at,
        "scheduled_end": notes.get("scheduled_end"),
        "started_at": job.started_at,
        "completed_at": job.completed_at,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "pickup_address": notes.get("pickup_address"),
        "delivery_address": notes.get("delivery_address"),
        "pickup_time": notes.get("pickup_time"),
        "delivery_time": notes.get("delivery_time"),
        "customer_name": job.customer_name,
        "customer_phone": job.customer_phone,
        "customer_notes": notes.get("customer_notes"),
        "notes": job.notes,
        "timeline": [_timeline_entry(row) for row in timeline_rows],
    }


async def get_job(db: AsyncSession, job_id: int) -> dict[str, Any] | None:
    """One job by id, or None when it does not exist."""
    job = await db.get(Job, job_id)
    if job is None:
        return None
    return await _job_payload(db, job)


async def _apply_status(
    db: AsyncSession, job: Job, *, status: str, note: str | None
) -> dict[str, Any]:
    """Move an already-loaded job to `status`, stamp the timestamps and record the transition."""
    job_id = job.id  # read before commit: the instance is expired afterwards
    from_status = job.status
    now = datetime.now(timezone.utc)
    job.status = status
    job.updated_at = now
    if status in STARTED_STATUSES and job.started_at is None:
        job.started_at = now
    if status in COMPLETED_STATUSES and job.completed_at is None:
        job.completed_at = now

    db.add(
        JobTimeline(
            job_id=job_id,
            event_type="status_change",
            event_data={"from_status": from_status, "to_status": status, "note": note},
        )
    )
    await db.commit()
    log.info("[JOBS] status id=%s %s -> %s", job_id, from_status, status)
    return await get_job(db, job_id)  # type: ignore[return-value]


async def update_job_status(
    db: AsyncSession, job_id: int, *, status: str, note: str | None
) -> dict[str, Any] | None:
    """Any job -> `status` (the admin portal's route). None when the id does not exist."""
    job = await db.get(Job, job_id)
    if job is None:
        return None
    return await _apply_status(db, job, status=status, note=note)


# ---- driver-facing (Phase C19) -----------------------------------------------------------------
# The driver app may only ever touch its own jobs, so both helpers below take the driver id from
# the token and treat anything else as absent rather than forbidden — see the route for why.

JOB_LIST_MAX = 100


async def list_jobs_for_driver(
    db: AsyncSession,
    driver_id: int,
    *,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """The jobs assigned to one driver, newest first."""
    filters = [Job.driver_ref == driver_id]
    if status is not None:
        filters.append(Job.status == status)

    rows = (
        await db.execute(
            select(Job)
            .where(*filters)
            .order_by(Job.created_at.desc().nullslast(), Job.id.desc())
            .limit(min(max(limit, 1), JOB_LIST_MAX))
            .offset(max(offset, 0))
        )
    ).scalars().all()

    total = await db.scalar(select(func.count()).select_from(Job).where(*filters)) or 0
    jobs = [await _job_payload(db, row) for row in rows]
    log.info(
        "[JOBS] driver_id=%s listed=%d total=%d status=%s",
        driver_id, len(jobs), total, status or "*",
    )
    return {"jobs": jobs, "total": total}


async def update_driver_job_status(
    db: AsyncSession, job_id: int, driver_id: int, *, status: str, note: str | None
) -> dict[str, Any] | None:
    """Move one of the driver's own jobs to `status`. None when it is not theirs to touch."""
    job = await db.get(Job, job_id)
    if job is None or job.driver_ref != driver_id:
        return None
    return await _apply_status(db, job, status=status, note=note)


async def delete_job(db: AsyncSession, job_id: int) -> bool:
    """Remove a job and its dependent rows. Returns False when the id does not exist.

    `job_timeline` / `job_route` / `job_note` reference `job(id)` with no ON DELETE CASCADE,
    so they are cleared explicitly in the same transaction.
    """
    if await db.get(Job, job_id) is None:
        return False

    for child in (JobTimeline, JobRoute, JobNote):
        await db.execute(delete(child).where(child.job_id == job_id))
    await db.execute(delete(Job).where(Job.id == job_id))
    await db.commit()
    log.info("[JOBS] deleted id=%s", job_id)
    return True
