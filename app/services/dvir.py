"""Persist DVIR (walk-around inspection) submissions from the driver app (Phase C20).

The mobile DVIR screen posts to `POST /api/maintenance/dvir`; this module owns the write half so
the route stays a thin auth + validation wrapper (the same split as `app/services/jobs.py`). It
imports no FastAPI, so it is unit-testable; `DvirError` carries the HTTP status the router should
answer with.

Two things the existing platform schema forces, and how they are handled:

* `work_orders` has **no** title/description/dvir columns. `ensure_workshop_tables` adds
  `title`, `description` and `dvir_id`, which is the only way a defect work order can carry the
  failed item labels and point back at the DVIR that raised it.
* `work_orders.vehicle_id` is the **Traccar device id** everywhere else in the app: the admin
  portal joins `business.vehicle_registry.traccar_device_id = work_orders.vehicle_id`, and the
  create-work-order modal fills the field from `/api/v1/vehicles/live`. A DVIR's vehicle, on the
  other hand, is a `business.vehicle_registry` row. The registry row is therefore translated to
  its `traccar_device_id` before the work order is written, so the portal shows the right truck.
"""

import json
import logging
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.business_vehicle import DriverVehicleAssignment, VehicleRegistry

log = logging.getLogger(__name__)

# A base64 data URL is ~4/3 the size of the binary payload, so ~2M characters caps the stored
# image near 1.5 MB. The route rejects anything larger with a 413 before this module is reached.
MAX_IMAGE_PAYLOAD_CHARS = 2_000_000

_DEFECT_STATUS = "fail"


class DvirError(Exception):
    """A DVIR submission the caller can act on, carrying the HTTP status to answer with."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def evaluate_checklist(checklist: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """FAIL if any item is `fail`, otherwise PASS, plus the failed item labels (in order)."""
    defects: list[str] = []
    for index, item in enumerate(checklist):
        if str(item.get("status") or "").strip().lower() == _DEFECT_STATUS:
            label = item.get("label") or item.get("id") or f"Item {index + 1}"
            defects.append(str(label))
    return ("fail", defects) if defects else ("pass", [])


async def _resolve_vehicle(
    db: AsyncSession, driver_id: int, vehicle_id: int | None
) -> VehicleRegistry:
    """The registry row for the requested vehicle, else the driver's active assignment.

    `vehicle_id` may be either the registry primary key or the Traccar device id: the two id
    spaces differ and the mobile build has not said which it sends, so both are tried in that
    order. Nothing is ever fabricated from the body — an unmatched id is a 400, not a new row.
    """
    if vehicle_id is not None:
        vehicle = await db.get(VehicleRegistry, vehicle_id)
        if vehicle is None:
            vehicle = (await db.execute(
                select(VehicleRegistry).where(VehicleRegistry.traccar_device_id == vehicle_id)
            )).scalars().first()
        if vehicle is None:
            raise DvirError("Unknown vehicle_id", 400)
        return vehicle

    vehicle = (await db.execute(
        select(VehicleRegistry)
        .join(DriverVehicleAssignment, DriverVehicleAssignment.vehicle_id == VehicleRegistry.id)
        .where(
            DriverVehicleAssignment.driver_id == driver_id,
            DriverVehicleAssignment.status == "active",
        )
        .order_by(DriverVehicleAssignment.assigned_at.desc())
        .limit(1)
    )).scalars().first()
    if vehicle is None:
        raise DvirError("No vehicle_id supplied and no active vehicle assigned to you", 400)
    return vehicle


async def _insert_dvir(
    db: AsyncSession,
    *,
    driver_id: int,
    vehicle: VehicleRegistry,
    inspection_type: str,
    odometer: float,
    odometer_photo: str | None,
    checklist: list[dict[str, Any]],
    signature_url: str,
    result: str,
) -> int:
    """Insert the DVIR row and return its id (no commit: the caller commits both writes)."""
    row = await db.execute(text("""
        INSERT INTO dvirs
            (driver_id, vehicle_id, vehicle_registration, type, odometer,
             odometer_photo, checklist, signature_url, result)
        VALUES
            (:driver_id, :vehicle_id, :vehicle_registration, :type, :odometer,
             :odometer_photo, :checklist, :signature_url, :result)
        RETURNING id
    """), {
        "driver_id": driver_id,
        "vehicle_id": vehicle.id,
        "vehicle_registration": vehicle.registration,
        "type": inspection_type,
        "odometer": odometer,
        "odometer_photo": odometer_photo,
        "checklist": json.dumps(checklist),
        "signature_url": signature_url,
        "result": result,
    })
    return int(row.scalar())


async def _insert_defect_work_order(
    db: AsyncSession,
    *,
    dvir_id: int,
    driver_id: int,
    vehicle: VehicleRegistry,
    inspection_type: str,
    odometer: float,
    defects: list[str],
) -> int:
    """Open one workshop job for a failed DVIR and return its id."""
    label = "Pre-Trip" if inspection_type == "pre" else "Post-Trip"
    title = f"{label} DVIR Defect"
    description = (
        f"Driver walk-around inspection failed: {', '.join(defects)}. "
        f"Reported odometer: {odometer:g} km."
    )
    row = await db.execute(text("""
        INSERT INTO work_orders
            (vehicle_id, driver_id, workshop_name, type, status, priority,
             title, description, dvir_id)
        VALUES
            (:vehicle_id, :driver_id, :workshop_name, :type, 'Pending', :priority,
             :title, :description, :dvir_id)
        RETURNING id
    """), {
        # Traccar device id, because that is the key the portal joins on (see module docstring).
        "vehicle_id": vehicle.traccar_device_id if vehicle.traccar_device_id is not None else vehicle.id,
        "driver_id": driver_id,
        "workshop_name": "Unassigned",
        "type": title,
        "priority": "High",
        "title": title,
        "description": description,
        "dvir_id": dvir_id,
    })
    return int(row.scalar())


async def create_dvir(
    db: AsyncSession,
    *,
    driver_id: int,
    vehicle_id: int | None,
    inspection_type: str,
    odometer: float,
    odometer_photo: str | None,
    checklist: list[dict[str, Any]],
    signature_url: str,
) -> dict[str, Any]:
    """Persist one DVIR, and one defect work order when it fails. Commits before returning.

    Raises `DvirError` (400) when the vehicle cannot be resolved. The DVIR and its work order are
    written in a single transaction, so a submission can never leave an orphan job behind.
    """
    result, defects = evaluate_checklist(checklist)
    vehicle = await _resolve_vehicle(db, driver_id, vehicle_id)

    dvir_id = await _insert_dvir(
        db,
        driver_id=driver_id,
        vehicle=vehicle,
        inspection_type=inspection_type,
        odometer=odometer,
        odometer_photo=odometer_photo,
        checklist=checklist,
        signature_url=signature_url,
        result=result,
    )

    work_order_id: int | None = None
    if result == "fail":
        work_order_id = await _insert_defect_work_order(
            db,
            dvir_id=dvir_id,
            driver_id=driver_id,
            vehicle=vehicle,
            inspection_type=inspection_type,
            odometer=odometer,
            defects=defects,
        )

    await db.commit()
    log.info(
        "[DVIR] created id=%s driver_id=%s vehicle_id=%s result=%s defects=%s work_order_id=%s",
        dvir_id, driver_id, vehicle.id, result, defects, work_order_id,
    )
    return {
        "dvir_id": dvir_id,
        "result": result,
        "work_order_id": work_order_id,
        "defects": defects,
    }
