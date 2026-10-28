"""Driver-facing endpoints (Phase C3/C4): profile, shift start/end and GPS forwarding.

Every route here is authenticated by `get_current_driver`, so the driver identity comes from
the token and never from the request body.
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_utils import get_current_driver
from app.db import get_db
from app.models.business import Driver
from app.models.business_shift import Shift
from app.models.business_vehicle import DriverVehicleAssignment, VehicleRegistry
from app.schemas.driver import (
    DriverProfileResponse,
    LocationRequest,
    LocationResponse,
    ShiftEndResponse,
    ShiftStartResponse,
)

log = logging.getLogger(__name__)

router = APIRouter(tags=["driver"])


async def _active_shift(db: AsyncSession, driver_id: int) -> Shift | None:
    return (await db.execute(
        select(Shift)
        .where(Shift.driver_ref == driver_id, Shift.status == "active")
        .order_by(Shift.started_at.desc())
    )).scalars().first()


@router.get("/profile", response_model=DriverProfileResponse)
async def get_profile(
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> DriverProfileResponse:
    """The signed-in driver's own record plus the registration of their active vehicle."""
    active_vehicle = (await db.execute(
        select(VehicleRegistry.registration)
        .join(
            DriverVehicleAssignment,
            DriverVehicleAssignment.vehicle_id == VehicleRegistry.id,
        )
        .where(
            DriverVehicleAssignment.driver_id == driver.id,
            DriverVehicleAssignment.status == "active",
        )
        # Admin assign closes the previous row, so at most one should be active; the newest
        # wins if a bad write ever leaves two.
        .order_by(DriverVehicleAssignment.assigned_at.desc())
        .limit(1)
    )).scalar_one_or_none()

    return DriverProfileResponse(
        driver_id=driver.id,
        name=driver.name,
        email=driver.email,
        phone=driver.phone,
        device_uniqueid=driver.device_uniqueid,
        status=driver.status,
        active_vehicle=active_vehicle,
    )


@router.post("/shift/start", response_model=ShiftStartResponse, status_code=201)
async def start_shift(
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> ShiftStartResponse:
    if await _active_shift(db, driver.id) is not None:
        raise HTTPException(status_code=400, detail="Shift already active")

    shift = Shift(
        driver_ref=driver.id,
        driver_uniqueid=driver.device_uniqueid,
        # The token is generated here, not trusted from the phone: shift_token is UNIQUE in
        # business.shift, so a client-supplied value would let one device block another.
        shift_token=int(datetime.now(timezone.utc).timestamp() * 1000),
        status="active",
    )
    db.add(shift)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        log.warning("[SHIFT] token collision driver_id=%s error=%s", driver.id, type(exc).__name__)
        raise HTTPException(
            status_code=409, detail="Concurrent shift start; retry the request"
        ) from exc
    await db.refresh(shift)
    log.info("[SHIFT] started shift_id=%s driver_id=%s", shift.id, driver.id)
    return ShiftStartResponse(
        shift_id=shift.id, shift_token=shift.shift_token, started_at=shift.started_at
    )


@router.post("/shift/end", response_model=ShiftEndResponse)
async def end_shift(
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> ShiftEndResponse:
    shift = await _active_shift(db, driver.id)
    if shift is None:
        raise HTTPException(status_code=400, detail="No active shift")

    shift.status = "ended"
    shift.ended_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(shift)
    log.info("[SHIFT] ended shift_id=%s driver_id=%s", shift.id, driver.id)
    return ShiftEndResponse(shift_id=shift.id, ended_at=shift.ended_at)


@router.post("/location", response_model=LocationResponse)
async def send_location(
    payload: LocationRequest,
    request: Request,
    driver: Driver = Depends(get_current_driver),
    db: AsyncSession = Depends(get_db),
) -> LocationResponse:
    shift = await _active_shift(db, driver.id)
    if shift is None:
        raise HTTPException(status_code=400, detail="Start shift first")

    forwarded = await request.app.state.traccar.send_position_osmand(
        uniqueid=driver.device_uniqueid,
        lat=payload.lat,
        lon=payload.lon,
        speed=payload.speed,
        bearing=payload.bearing,
    )
    if not forwarded:
        raise HTTPException(status_code=502, detail="Traccar unavailable")

    # No local write: Traccar is the position store for this path.
    return LocationResponse(status="forwarded", device_uniqueid=driver.device_uniqueid, shift_id=shift.id)
