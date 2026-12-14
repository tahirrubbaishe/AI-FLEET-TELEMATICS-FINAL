"""Contracts for the admin portal Jobs CRUD routes (Phase C17).

`JobCreate` mirrors the body `static/script.js` posts from the create-job modal
(`document.getElementById('create-job-form')` submit handler). The modal collects more
fields than `business.job` has columns, so the extras are grouped here under the same names
the form uses and persisted into the table's `notes` JSONB by the service; nothing is
dropped, and nothing is invented as a column.

`JobResponse` is the shape `openJobDetail()` renders: it reads `id`, `title`, `job_type`,
`priority`, `status`, `driver_name`, `device_id`, `scheduled_start`, `route_id`,
`pickup_address`, `delivery_address`, `pickup_time`, `delivery_time`, `customer_name`,
`customer_phone`, `customer_notes`, `driver_id` and `timeline`.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

# The label set the create form's <select id="job-priority"> offers.
JobPriority = Literal["low", "normal", "high", "urgent"]

# 'pending' is the column default; the rest are the statuses the Jobs tab's filter lists
# (script.js:11309-11317) plus the terminal ones the status route accepts.
JobStatus = Literal[
    "pending",
    "assigned",
    "accepted",
    "in_progress",
    "arrived",
    "completed",
    "rejected",
    "cancelled",
    "failed",
]


class JobCreate(BaseModel):
    """`POST /api/v1/driver/admin/jobs/create` body, field-for-field as the modal sends it."""

    driver_id: int
    title: str | None = None
    job_type: str = "delivery"
    priority: JobPriority = "normal"
    description: str | None = None
    pickup_address: str | None = None
    delivery_address: str | None = None
    pickup_time: datetime | None = None
    delivery_time: datetime | None = None
    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    customer_name: str | None = None
    customer_phone: str | None = None
    customer_notes: str | None = None
    # Not sent by today's modal, but the JobCreate brief names it; when absent the service
    # falls back to the driver's current active assignment.
    vehicle_id: int | None = None
    shift_id: int | None = None


class JobStatusUpdate(BaseModel):
    """`PUT /api/v1/driver/admin/jobs/{job_id}/status` body."""

    status: JobStatus
    note: str | None = Field(default=None, max_length=1000)


class JobTimelineEntry(BaseModel):
    """One row of the detail modal's "Status Timeline" (script.js:11677-11685)."""

    created_at: datetime
    from_status: str | None = None
    to_status: str | None = None
    note: str | None = None


class JobResponse(BaseModel):
    """One job in the shape the detail modal reads. Column-backed fields keep their names."""

    id: int
    job_number: str
    title: str | None = None
    job_type: str
    status: str
    priority: str | None = None
    priority_level: int | None = None
    description: str | None = None

    driver_id: int | None = None
    driver_name: str | None = None
    driver_uniqueid: str | None = None

    device_id: int | None = None
    device_uniqueid: str

    vehicle_registry_id: int | None = None
    shift_id: int | None = None
    route_id: int | None = None

    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    pickup_address: str | None = None
    delivery_address: str | None = None
    pickup_time: datetime | None = None
    delivery_time: datetime | None = None
    customer_name: str | None = None
    customer_phone: str | None = None
    customer_notes: str | None = None
    notes: dict[str, Any] | None = None

    timeline: list[JobTimelineEntry] = Field(default_factory=list)


# The statuses a driver may set on their own job (Phase C19). `pending` and `assigned` are a
# dispatcher's decision and `cancelled` is the portal's, so none of the three are offered here.
DriverJobStatus = Literal[
    "accepted",
    "in_progress",
    "arrived",
    "completed",
    "rejected",
    "failed",
]


class DriverJobStatusUpdate(BaseModel):
    """`PUT /api/v1/driver/jobs/{job_id}/status` body."""

    status: DriverJobStatus
    note: str | None = Field(default=None, max_length=1000)


class DriverJobListResponse(BaseModel):
    """`GET /api/v1/driver/jobs` — the signed-in driver's own jobs, newest first."""

    jobs: list[JobResponse] = Field(default_factory=list)
    total: int
