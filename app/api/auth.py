"""Driver registration and login endpoints."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth_utils import create_access_token
from app.core.config import settings
from app.core.security import verify_password
from app.db import get_db
from app.models.business import Driver
from app.schemas.auth import (
    DriverLoginRequest,
    DriverLoginResponse,
    DriverRegisterRequest,
    DriverRegisterResponse,
)
from app.services.registration import register_driver

log = logging.getLogger(__name__)

router = APIRouter(tags=["auth"])


@router.post("/register", response_model=DriverRegisterResponse, status_code=201)
async def register(payload: DriverRegisterRequest, request: Request,
                   db: AsyncSession = Depends(get_db)) -> DriverRegisterResponse:
    result = await register_driver(payload, db, request.app.state.traccar)
    return DriverRegisterResponse(**result)


@router.post("/login", response_model=DriverLoginResponse)
async def login(
    payload: DriverLoginRequest, db: AsyncSession = Depends(get_db)
) -> DriverLoginResponse:
    email = payload.email.strip().lower()
    driver = (await db.execute(
        select(Driver).where(Driver.email == email)
    )).scalar_one_or_none()

    if driver is None:
        # Unknown account and wrong password get one identical response, so the endpoint
        # cannot be used to enumerate which emails are registered.
        log.warning("[LOGIN] rejected reason=unknown_email")
        raise HTTPException(status_code=401, detail="Invalid email or password")

    if not verify_password(payload.password, driver.password_hash):
        log.warning("[LOGIN] rejected reason=bad_password driver_id=%s", driver.id)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = create_access_token(driver.id)
    log.info("[LOGIN] ok driver_id=%s", driver.id)
    # The phone forwards GPS straight to Traccar's OsmAnd listener, so it needs the device
    # id plus the listener URL. `driver.device_uniqueid` is the device's uniqueId in Traccar
    # (set at registration), so it doubles as the OsmAnd `id` parameter.
    return DriverLoginResponse(
        access_token=token,
        token_type="bearer",
        driver_id=driver.id,
        traccar_device_id=driver.traccar_device_id,
        traccar_unique_id=driver.device_uniqueid,
        traccar_url=settings.osmand_url,
    )
