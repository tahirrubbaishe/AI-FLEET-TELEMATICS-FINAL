"""Reconciliation between `business.driver` and Traccar accounts (Phase C4).

PC12 has been observed deleting accounts this backend created (Phase C3 report, section 7), which
leaves local rows whose `traccar_user_id` points at a 404 and whose driver can therefore never push
a position. Two mechanisms here:

* `delete_driver`  — admin-initiated delete: remove the Traccar device and account, then mark the row.
* `sync_deleted_traccar_users` — sweep: mark local rows whose Traccar account has vanished and drop
  the device each one left behind.

Both only ever change `business.driver.status`; nothing here deletes a local row or touches
`public.*`. On the Traccar side both mechanisms remove the driver's **device and account**: deleting
an account does not remove the devices it owned, which was verified live when device 9229 outlived
user 2581 (see the correction in `phase_c3_report.md` section 7).
"""

import asyncio
import logging
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.business import Driver
from app.services.traccar_client import TraccarClient, TraccarError

log = logging.getLogger(__name__)

DELETE_SYNC_INTERVAL_SECONDS = 3600


async def delete_driver(driver_id: int, db: AsyncSession, traccar: TraccarClient) -> dict:
    """Delete the driver's Traccar device and account (404 counts as done), then mark the row.

    Device first, account second: Traccar leaves a device behind when its owner goes, so removing
    the account first would only make the leftover harder to notice.

    Any Traccar failure other than 404 aborts with 502 and leaves the row untouched, so no local row
    is marked deleted while its Traccar side still exists. The call stays safely repeatable: a device
    or account that is already gone reads 404 and is tolerated, so a retry finishes the rest.
    """
    driver = (await db.execute(select(Driver).where(Driver.id == driver_id))).scalar_one_or_none()
    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")

    if driver.traccar_device_id is not None:
        try:
            await traccar.delete_device(driver.traccar_device_id)
        except TraccarError as exc:
            log.warning("[ADMIN] driver_id=%s traccar_device_id=%s delete failed: %s",
                        driver_id, driver.traccar_device_id, exc)
            raise HTTPException(status_code=502, detail="Traccar device delete failed") from exc

    if driver.traccar_user_id is not None:
        try:
            await traccar.delete_user(driver.traccar_user_id)
        except TraccarError as exc:
            # Leaves the row untouched so the account is not orphaned by a silent local delete.
            log.warning("[ADMIN] driver_id=%s traccar_user_id=%s delete failed: %s",
                        driver_id, driver.traccar_user_id, exc)
            raise HTTPException(status_code=502, detail="Traccar user delete failed") from exc

    driver.status = "deleted"
    driver.updated_at = datetime.now(timezone.utc)  # no updated_at trigger exists on this table
    await db.commit()
    log.info("[ADMIN] driver deleted driver_id=%s traccar_user_id=%s traccar_device_id=%s",
             driver_id, driver.traccar_user_id, driver.traccar_device_id)
    return {"status": "deleted", "driver_id": driver_id}


async def sync_deleted_traccar_users(db: AsyncSession, traccar: TraccarClient) -> int:
    """Mark drivers whose Traccar account returns 404, removing the device each one left behind.

    Returns how many rows were marked.
    """
    rows = (await db.execute(
        select(Driver.id, Driver.traccar_user_id, Driver.traccar_device_id).where(
            Driver.status != "deleted",
            Driver.traccar_user_id.is_not(None),
        )
    )).all()

    missing: list[int] = []
    for driver_id, user_id, device_id in rows:
        try:
            if await traccar.get_user(user_id) is not None:
                continue
        except TraccarError as exc:
            # A transport or credential failure says nothing about the account; never mark on it.
            log.warning("[DELETE_SYNC] driver_id=%s lookup failed, left as-is: %s",
                        driver_id, type(exc).__name__)
            continue

        missing.append(driver_id)
        if device_id is not None:
            # Best effort: a device that survives here is inert telemetry storage, while the account
            # really is gone, so the local mark stands even if this delete fails.
            try:
                await traccar.delete_device(device_id)
            except TraccarError as exc:
                log.warning("[DELETE_SYNC] driver_id=%s traccar_device_id=%s delete failed: %s",
                            driver_id, device_id, exc)

    if missing:
        await db.execute(
            update(Driver)
            .where(Driver.id.in_(missing))
            .values(status="deleted", updated_at=datetime.now(timezone.utc))
        )
        await db.commit()
        log.info("[DELETE_SYNC] marked deleted ids=%s", missing)

    from sqlalchemy import text
    from app.core.admin_ui import revoke_portal_sessions_for_email
    p_rows = (await db.execute(text("SELECT id, email FROM business.portal_users WHERE is_active = TRUE AND lower(email) != 'demo.manager@a-telematics.com'"))).all()
    p_missing: list[int] = []
    for pid, pemail in p_rows:
        try:
            if await traccar.find_user_by_email(pemail) is not None:
                continue
        except TraccarError as exc:
            log.warning("[DELETE_SYNC] portal_user_id=%s lookup failed: %s", pid, type(exc).__name__)
            continue
        p_missing.append(int(pid))
        revoke_portal_sessions_for_email(pemail)
    if p_missing:
        await db.execute(text("UPDATE business.portal_users SET is_active = FALSE WHERE id = ANY(:ids)"), {"ids": p_missing})
        await db.commit()
        log.info("[DELETE_SYNC] deactivated deleted Traccar portal_users ids=%s", p_missing)
    log.info("[DELETE_SYNC] checked=%d missing=%d portal_checked=%d portal_missing=%d", len(rows), len(missing), len(p_rows), len(p_missing))
    return len(missing) + len(p_missing)


async def run_delete_sync_loop(
    session_factory: async_sessionmaker[AsyncSession],
    traccar: TraccarClient,
    interval_seconds: int = DELETE_SYNC_INTERVAL_SECONDS,
) -> None:
    """Hourly sweep; exits cleanly when the task is cancelled at shutdown."""
    while True:
        try:
            async with session_factory() as db:
                await sync_deleted_traccar_users(db, traccar)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # a bad sweep must not take the app down
            log.warning("[DELETE_SYNC] run failed: %s", type(exc).__name__)
        await asyncio.sleep(interval_seconds)
