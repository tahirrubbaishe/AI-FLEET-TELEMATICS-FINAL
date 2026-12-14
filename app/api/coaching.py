import logging
from typing import List, Optional
import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from app.db import SessionLocal
from app.core.admin_ui import get_scoped_device_ids, require_portal_session

log = logging.getLogger(__name__)
EXPO_PUSH_URL = "https://exp.host"
coaching_router = APIRouter(prefix="/api/analytics/driver/coaching", tags=["driver-coaching"])


class CoachingSendIn(BaseModel):
    driver_id: Optional[int] = None
    device_id: Optional[int] = None
    driver_name: str = "Driver"
    vehicle_name: str = "Vehicle"
    category: str = "eco_driving"
    message: str
    channels: List[str] = ["driver_app", "alert_log"]


async def ensure_coaching_table(db) -> None:
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.driver_coaching_logs (id SERIAL PRIMARY KEY, driver_id INT, device_id INT, driver_name VARCHAR(120), vehicle_name VARCHAR(120), category VARCHAR(50), message TEXT NOT NULL, channels VARCHAR(120), created_at TIMESTAMP DEFAULT NOW())"))
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.driver_push_tokens (id SERIAL PRIMARY KEY, driver_id INT NOT NULL, token TEXT NOT NULL UNIQUE, platform VARCHAR(20) DEFAULT 'android', device_id VARCHAR(120), updated_at TIMESTAMP DEFAULT NOW())"))
    await db.commit()


async def _send_expo_coaching_push(db, driver_id: Optional[int], title: str, message: str, coaching_id: int, device_id: Optional[int]) -> dict:
    if not driver_id:
        return {"sent": 0, "reason": "no_driver_id"}
    rows = (await db.execute(text("SELECT DISTINCT token FROM business.driver_push_tokens WHERE driver_id = :did AND token IS NOT NULL"), {"did": int(driver_id)})).fetchall()
    tokens = [str(r[0]).strip() for r in rows if r[0] and str(r[0]).strip().startswith(("ExponentPushToken[", "ExpoPushToken["))]
    if not tokens:
        return {"sent": 0, "reason": "no_expo_tokens"}
    payloads = [
        {
            "to": tk,
            "sound": "default",
            "title": title,
            "body": message,
            "priority": "high",
            "channelId": "default",
            "data": {"type": "driver_coaching", "coaching_id": coaching_id, "driver_id": int(driver_id), "device_id": device_id},
        }
        for tk in tokens
    ]
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(EXPO_PUSH_URL, json=payloads, headers={"Accept": "application/json", "Content-Type": "application/json"})
            resp.raise_for_status()
            return {"sent": len(tokens), "expo": resp.json()}
    except Exception as exc:
        log.warning("[COACHING] Expo push failed driver_id=%s: %s", driver_id, exc)
        return {"sent": 0, "error": str(exc)}


@coaching_router.post("/send")
async def send_driver_coaching(body: CoachingSendIn, _: None = Depends(require_portal_session)):
    from app.core.admin_ui import assert_device_in_scope
    assert_device_in_scope(body.get('device_id') if isinstance(body, dict) else getattr(body, 'device_id', None))
    async with SessionLocal() as db:
        await ensure_coaching_table(db)
        target_driver_id = body.driver_id
        if not target_driver_id and body.device_id:
            drow = (await db.execute(text("SELECT id FROM business.driver WHERE traccar_device_id = :dev LIMIT 1"), {"dev": int(body.device_id)})).first()
            if drow:
                target_driver_id = int(drow[0])
        ch_str = ",".join(body.channels)
        cid = (await db.execute(text("INSERT INTO business.driver_coaching_logs (driver_id, device_id, driver_name, vehicle_name, category, message, channels) VALUES (:did, :dev, :dn, :vn, :cat, :msg, :ch) RETURNING id"), {"did": target_driver_id, "dev": body.device_id, "dn": body.driver_name, "vn": body.vehicle_name, "cat": body.category, "msg": body.message, "ch": ch_str})).scalar()
        if target_driver_id and "driver_app" in body.channels:
            await db.execute(text("CREATE TABLE IF NOT EXISTS business.driver_messages (id SERIAL PRIMARY KEY, driver_id INT, driver_name VARCHAR(120), channel VARCHAR(40), sender VARCHAR(40), body TEXT, created_at TIMESTAMP DEFAULT NOW())"))
            await db.execute(text("INSERT INTO business.driver_messages (driver_id, driver_name, channel, sender, body) VALUES (:did, :dn, 'Dispatch', 'dispatcher', :msg)"), {"did": target_driver_id, "dn": body.driver_name, "msg": f"[Eco-Driving Coaching] {body.message}"})
        await db.execute(text("INSERT INTO business.alert_notifications (dedup_key, event_type, severity, vehicle_name, title, message, channels, recipient, delivery_status) VALUES (:dk, 'driver_coaching', 'info', :vn, :ttl, :msg, :ch, :dn, 'sent')"), {"dk": f"coach_{cid}", "vn": body.vehicle_name, "ttl": f"Driver Coaching: {body.driver_name}", "msg": body.message, "ch": ch_str, "dn": body.driver_name})
        await db.commit()
        push_res = await _send_expo_coaching_push(db, target_driver_id, f"Driver Coaching: {body.vehicle_name}", body.message, int(cid), body.device_id)
    return {"ok": True, "id": cid, "delivered_to": body.driver_name, "channels": body.channels, "push": push_res}


@coaching_router.get("/history")
async def coaching_history(device_id: Optional[int] = None, _: None = Depends(require_portal_session)):
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        return {"logs": []}
    async with SessionLocal() as db:
        await ensure_coaching_table(db)
        if device_id:
            if sids is not None and int(device_id) not in set(sids):
                return {"logs": []}
            rows = (await db.execute(text("SELECT * FROM business.driver_coaching_logs WHERE device_id = :d ORDER BY id DESC LIMIT 15"), {"d": device_id})).mappings().all()
        else:
            rows = (await db.execute(text("SELECT * FROM business.driver_coaching_logs WHERE (:sids_null OR device_id = ANY(:sids)) ORDER BY id DESC LIMIT 20"), {"sids_null": sids is None, "sids": sids or []})).mappings().all()
    return {"logs": [dict(r) for r in rows]}
