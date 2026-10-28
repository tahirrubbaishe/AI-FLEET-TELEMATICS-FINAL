"""Admin endpoints (Phase C3): vehicle registry upsert and driver-vehicle assignment.

Authenticated by a static `X-Admin-Key` header from the environment, which is the interim
gate the brief specifies; it is not a session and carries no user identity. Real admin auth is
still owed before this is exposed to anything other than local testing.
"""

import hmac
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db import get_db
from app.schemas.admin import (
    DriverDeleteResponse,
    VehicleAssignRequest,
    VehicleAssignResponse,
    VehicleRegistryRequest,
    VehicleRegistryResponse,
)
from app.services import vehicle_registry as registry
from app.services.delete_sync import delete_driver as delete_driver_row

log = logging.getLogger(__name__)

router = APIRouter(tags=["admin"])


async def require_admin_key(x_admin_key: str | None = Header(default=None)) -> None:
    if not settings.admin_api_key:
        log.error("ADMIN_API_KEY is not configured; admin routes are disabled")
        raise HTTPException(status_code=503, detail="Admin access is not configured")
    if x_admin_key is None or not hmac.compare_digest(x_admin_key, settings.admin_api_key):
        # compare_digest so a wrong key cannot be rebuilt one character at a time by timing.
        raise HTTPException(status_code=401, detail="Invalid admin key")


@router.delete(
    "/driver/{driver_id}",
    response_model=DriverDeleteResponse,
    dependencies=[Depends(require_admin_key)],
)
async def delete_driver(
    driver_id: int, request: Request, db: AsyncSession = Depends(get_db)
) -> DriverDeleteResponse:
    result = await delete_driver_row(driver_id, db, request.app.state.traccar)
    return DriverDeleteResponse(**result)


@router.post(
    "/vehicle/registry",
    response_model=VehicleRegistryResponse,
    status_code=201,
    dependencies=[Depends(require_admin_key)],
)
async def create_vehicle(
    payload: VehicleRegistryRequest, db: AsyncSession = Depends(get_db)
) -> VehicleRegistryResponse:
    registration = payload.registration.strip()
    try:
        vehicle_id, created = await registry.upsert_vehicle(
            db, registration=registration, **payload.model_dump(exclude={"registration"})
        )
    except LookupError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    log.info("[ADMIN] vehicle registration=%s id=%s created=%s", registration, vehicle_id, created)
    return VehicleRegistryResponse(vehicle_id=vehicle_id, registration=registration, created=created)


@router.post(
    "/vehicle/assign",
    response_model=VehicleAssignResponse,
    status_code=201,
    dependencies=[Depends(require_admin_key)],
)
async def assign_vehicle(
    payload: VehicleAssignRequest, db: AsyncSession = Depends(get_db)
) -> VehicleAssignResponse:
    vehicle = await registry.get_vehicle_by_registration(db, payload.registration.strip())
    if vehicle is None:
        raise HTTPException(status_code=404, detail="Vehicle not found")

    try:
        result = await registry.assign_driver_vehicle(
            db,
            driver_id=payload.driver_id,
            vehicle_id=vehicle.id,
            assigned_by=payload.assigned_by,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    log.info(
        "[ADMIN] assigned assignment_id=%s driver_id=%s vehicle_id=%s ended_previous=%s",
        result["assignment_id"], payload.driver_id, vehicle.id, result["ended_previous"],
    )
    return VehicleAssignResponse(
        assignment_id=result["assignment_id"],
        status="assigned",
        vehicle_id=result["vehicle_id"],
        driver_id=result["driver_id"],
        ended_previous=result["ended_previous"],
    )
