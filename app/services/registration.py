"""Registration saga: provision in Traccar first, persist in `business.driver` second,
compensate (delete device, delete user, roll back) on any failure.
"""

import logging

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import hash_password
from app.models.business import Driver
from app.schemas.auth import DriverRegisterRequest
from app.services.traccar_client import TraccarClient

log = logging.getLogger(__name__)

SOURCE_HARDWARE_IMEI = "hardware_imei"
SOURCE_GENERATED = "generated"

# Literal, schema-qualified: nextval is not transactional, so a rolled-back saga still
# consumes this number. Gaps are expected and harmless.
FALLBACK_IMEI_SQL = text("SELECT nextval('business.fallback_imei_seq')")


def valid_imei(imei: str | None) -> bool:
    return bool(imei) and len(imei) == 15 and imei.isdigit()


async def resolve_uniqueid(db: AsyncSession, imei: str | None) -> tuple[str, str]:
    if valid_imei(imei):
        return imei, SOURCE_HARDWARE_IMEI
    seq = await db.scalar(FALLBACK_IMEI_SQL)
    if seq is None:
        raise HTTPException(status_code=503, detail="Fallback IMEI sequence unavailable")
    return f"99999{int(seq):010d}", SOURCE_GENERATED


async def _compensate(db: AsyncSession, traccar: TraccarClient, user: dict | None,
                      device: dict | None) -> None:
    await db.rollback()
    # Reverse order of creation: detach the device before removing its owner.
    for label, delete, obj in (("delete_device", traccar.delete_device, device),
                               ("delete_user", traccar.delete_user, user)):
        if obj is None:
            continue
        try:
            await delete(int(obj["id"]))
            log.info("[SAGA] step=%s ok id=%s", label, obj["id"])
        except Exception as exc:  # compensation must not mask the original failure
            log.error("[SAGA] step=%s FAILED id=%s error=%s - manual cleanup required",
                      label, obj.get("id"), type(exc).__name__)


async def register_driver(payload: DriverRegisterRequest, db: AsyncSession,
                          traccar: TraccarClient) -> dict:
    email = payload.email.strip().lower()
    name = payload.name.strip()

    # 1. local email duplicate (cheap check first, so a fallback number is not burned)
    if await db.scalar(select(Driver.id).where(Driver.email == email)) is not None:
        log.warning("[SAGA] step=local_email_check result=duplicate")
        raise HTTPException(status_code=409, detail="Email already registered")
    log.info("[SAGA] step=local_email_check ok")

    # 2. device identity: hardware IMEI or a generated fallback
    uniqueid, source = await resolve_uniqueid(db, payload.imei)
    log.info("[SAGA] step=uniqueid_resolved source=%s length=%d", source, len(uniqueid))

    # 3. local device duplicate
    if await db.scalar(select(Driver.id).where(Driver.device_uniqueid == uniqueid)) is not None:
        log.warning("[SAGA] step=local_device_check result=duplicate")
        raise HTTPException(status_code=409, detail="Device already registered")
    log.info("[SAGA] step=local_device_check ok")

    # 4/5. upstream Traccar state is authoritative; never assume it is empty
    if await traccar.find_user_by_email(email) is not None:
        log.warning("[SAGA] step=traccar_user_check result=exists")
        raise HTTPException(status_code=409, detail="Email already registered in Traccar")
    log.info("[SAGA] step=traccar_user_check ok")

    if await traccar.find_device_by_unique_id(uniqueid) is not None:
        log.warning("[SAGA] step=traccar_device_check result=exists")
        raise HTTPException(status_code=409, detail="Device already registered in Traccar")
    log.info("[SAGA] step=traccar_device_check ok")

    user: dict | None = None
    device: dict | None = None
    try:
        user = await traccar.create_user(name=name, email=email, password=payload.password)
        log.info("[SAGA] step=create_traccar_user ok id=%s", user["id"])

        device = await traccar.create_traccar_device(
            driver_name=f"Driver: {name}", unique_id=uniqueid
        )
        log.info("[SAGA] step=create_traccar_device ok id=%s", device["id"])

        await traccar.link_permission(user_id=int(user["id"]), device_id=int(device["id"]))
        log.info("[SAGA] step=link_permission ok")

        driver = Driver(
            email=email,
            name=name,
            phone=payload.phone,
            password_hash=hash_password(payload.password),
            traccar_user_id=int(user["id"]),
            traccar_device_id=int(device["id"]),
            device_uniqueid=uniqueid,
            device_uniqueid_source=source,
            status="active",
        )
        db.add(driver)
        await db.commit()
        await db.refresh(driver)
        log.info("[SAGA] step=db_insert ok driver_id=%s", driver.id)
    except IntegrityError as exc:
        await _compensate(db, traccar, user, device)
        log.warning("[SAGA] step=db_insert duplicate_key error=%s", type(exc).__name__)
        raise HTTPException(status_code=409, detail="Email or device already registered") from exc
    except Exception as exc:
        await _compensate(db, traccar, user, device)
        log.error("[SAGA] step=failed error=%s", type(exc).__name__)
        raise HTTPException(
            status_code=500, detail="Registration failed; partial provisioning rolled back"
        ) from exc

    return {
        "success": True,
        "message": "Registration successful",
        "provisioning": {"traccar_account": "created", "gps_device": "created", "state": "active"},
        "driver_id": int(driver.id),
        "traccar_user_id": int(driver.traccar_user_id),
        "traccar_device_id": int(driver.traccar_device_id),
        "device_uniqueid": driver.device_uniqueid,
        "device_uniqueid_source": driver.device_uniqueid_source,
    }
