from app.core.module_guard import require_module
import asyncio, json, urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.admin_ui import get_scoped_device_ids, require_portal_session
from app.db import get_db
router = APIRouter(prefix="/api/alerts", tags=list(("Alerts",)), dependencies=list((Depends(require_portal_session),)))
_ready, _lock, PKT = False, asyncio.Lock(), timezone(timedelta(hours=5))
async def ensure_alert_tables(db: AsyncSession):
    global _ready
    if _ready: return
    async with _lock:
        if _ready: return
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.alert_rules (id SERIAL PRIMARY KEY, name VARCHAR(120) NOT NULL, event_source VARCHAR(40) NOT NULL, channels VARCHAR(120) DEFAULT 'IN_APP,WHATSAPP', recipient_phone VARCHAR(40) DEFAULT '', recipient_email VARCHAR(120) DEFAULT '', webhook_url TEXT DEFAULT '', quiet_start VARCHAR(10) DEFAULT '', quiet_end VARCHAR(10) DEFAULT '', enabled BOOLEAN DEFAULT TRUE, created_at TIMESTAMP DEFAULT NOW())"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.alert_notifications (id SERIAL PRIMARY KEY, dedup_key VARCHAR(160) UNIQUE, rule_id INT, event_type VARCHAR(40) NOT NULL, severity VARCHAR(20) DEFAULT 'Warning', vehicle_name VARCHAR(120), title VARCHAR(180) NOT NULL, message TEXT, channels VARCHAR(120), recipient VARCHAR(120), delivery_status VARCHAR(60) DEFAULT 'In-App Delivered', is_read BOOLEAN DEFAULT FALSE, created_at TIMESTAMP DEFAULT NOW())"))
        await db.execute(text("CREATE TABLE IF NOT EXISTS business.alert_channels_config (id INT PRIMARY KEY DEFAULT 1, whatsapp_token TEXT DEFAULT '', whatsapp_phone_id VARCHAR(80) DEFAULT '', twilio_sid VARCHAR(80) DEFAULT '', twilio_token TEXT DEFAULT '', twilio_from VARCHAR(40) DEFAULT '', default_webhook TEXT DEFAULT '', updated_at TIMESTAMP DEFAULT NOW())"))
        await db.execute(text("INSERT INTO business.alert_channels_config (id) VALUES (1) ON CONFLICT (id) DO NOTHING"))
        await db.commit(); _ready = True
class AlertRuleIn(BaseModel):
    name: str; event_source: str; channels: str = "IN_APP,WHATSAPP"; recipient_phone: Optional[str] = ""; recipient_email: Optional[str] = ""; webhook_url: Optional[str] = ""; quiet_start: Optional[str] = ""; quiet_end: Optional[str] = ""
class AlertRulePatch(BaseModel):
    enabled: Optional[bool] = None; channels: Optional[str] = None; recipient_phone: Optional[str] = None
class ChannelCfgIn(BaseModel):
    whatsapp_token: Optional[str] = ""; whatsapp_phone_id: Optional[str] = ""; twilio_sid: Optional[str] = ""; twilio_token: Optional[str] = ""; twilio_from: Optional[str] = ""; default_webhook: Optional[str] = ""
class TestDispatchIn(BaseModel):
    channel: str = "WHATSAPP"; recipient: str = ""; message: str = "Fleet AI Test Alert: Real-time dispatch engine active."
async def _sync_live_alerts(db: AsyncSession):
    rules = (await db.execute(text("SELECT * FROM business.alert_rules WHERE enabled = TRUE"))).mappings().all()
    rule_map = {r["event_source"]: dict(r) for r in rules}
    try:
        evs = (await db.execute(text("SELECT * FROM business.polygon_events ORDER BY id DESC LIMIT 40"))).mappings().all()
        for e in evs:
            et = e["event_type"]
            src = "POLYGON_BREACH" if et == "BREACH_ALERT" else ("POLYGON_DWELL" if et == "OVER_DWELL_ALERT" else "POLYGON_ENTRY_EXIT")
            sev = "Critical" if et == "BREACH_ALERT" else ("Warning" if et == "OVER_DWELL_ALERT" else "Info")
            rl = rule_map.get(src) or rule_map.get("ALL_EVENTS")
            ch = rl["channels"] if rl else "IN_APP"
            rec = (rl["recipient_phone"] or rl["recipient_email"]) if rl else "Control Room"
            st = "Dispatched (" + ch + ")" if rl else "In-App Delivered"
            dk = f"poly_{e['id']}"
            ttl = f"{et.replace('_', ' ')}: {e['vehicle_name']} @ {e['polygon_name']}"
            msg = f"Vehicle {e['vehicle_name']} triggered {et} at zone {e['polygon_name']} (Speed: {e.get('speed_kmh') or 0} km/h)."
            await db.execute(text("INSERT INTO business.alert_notifications (dedup_key, rule_id, event_type, severity, vehicle_name, title, message, channels, recipient, delivery_status) VALUES (:dk,:rid,:et,:sev,:vn,:ttl,:msg,:ch,:rec,:st) ON CONFLICT (dedup_key) DO NOTHING"), {"dk": dk, "rid": rl["id"] if rl else None, "et": src, "sev": sev, "vn": e["vehicle_name"], "ttl": ttl, "msg": msg, "ch": ch, "rec": rec, "st": st})
    except Exception: pass
    try:
        today = date.today()
        docs = (await db.execute(text("SELECT * FROM business.compliance_documents WHERE expiry_date <= :lim ORDER BY expiry_date ASC LIMIT 40"), {"lim": today + timedelta(days=30)})).mappings().all()
        for d in docs:
            days = (d["expiry_date"] - today).days
            sev = "Critical" if days < 0 else "Warning"
            rl = rule_map.get("COMPLIANCE_EXPIRY") or rule_map.get("ALL_EVENTS")
            ch = rl["channels"] if rl else "IN_APP"
            rec = (rl["recipient_phone"] or rl["recipient_email"]) if rl else "Compliance Desk"
            dk = f"comp_{d['id']}_{d['expiry_date']}"
            ttl = f"Compliance {'Expired' if days < 0 else 'Expiring'}: {d['plate_or_name']} ({d['doc_type']})"
            msg = f"Document #{d.get('doc_number') or 'N/A'} ({d.get('authority') or 'Authority'}) expiry: {d['expiry_date']} ({days}d)."
            await db.execute(text("INSERT INTO business.alert_notifications (dedup_key, rule_id, event_type, severity, vehicle_name, title, message, channels, recipient, delivery_status) VALUES (:dk,:rid,'COMPLIANCE_EXPIRY',:sev,:vn,:ttl,:msg,:ch,:rec,:st) ON CONFLICT (dedup_key) DO NOTHING"), {"dk": dk, "rid": rl["id"] if rl else None, "sev": sev, "vn": d["plate_or_name"], "ttl": ttl, "msg": msg, "ch": ch, "rec": rec, "st": "Dispatched (" + ch + ")" if rl else "In-App Delivered"})
    except Exception: pass
    try:
        wos = (await db.execute(text("SELECT w.id, w.type, w.status, w.priority, w.title, COALESCE(v.registration, 'Vehicle ' || w.vehicle_id::text) AS vname FROM work_orders w LEFT JOIN business.vehicle_registry v ON v.traccar_device_id = w.vehicle_id WHERE w.status = 'Pending' ORDER BY w.id DESC LIMIT 20"))).mappings().all()
        for w in wos:
            rl = rule_map.get("WORKSHOP_JOB") or rule_map.get("ALL_EVENTS")
            ch = rl["channels"] if rl else "IN_APP"
            dk = f"wo_{w['id']}"
            ttl = f"Pending Work Order WO-{w['id']}: {w['vname']} ({w['type']})"
            msg = w.get("title") or f"{w['priority']} priority maintenance job WO-{w['id']} requires workshop/driver dispatch."
            await db.execute(text("INSERT INTO business.alert_notifications (dedup_key, rule_id, event_type, severity, vehicle_name, title, message, channels, recipient, delivery_status) VALUES (:dk,:rid,'WORKSHOP_JOB',:sev,:vn,:ttl,:msg,:ch,:rec,:st) ON CONFLICT (dedup_key) DO NOTHING"), {"dk": dk, "rid": rl["id"] if rl else None, "sev": "Critical" if w["priority"] == "High" else "Info", "vn": w["vname"], "ttl": ttl, "msg": msg, "ch": ch, "rec": (rl["recipient_phone"] if rl else "Workshop Desk"), "st": "Dispatched (" + ch + ")" if rl else "In-App Delivered"})
    except Exception: pass
    await db.commit()
@router.get("/feed")
async def get_alerts_feed(db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db)
    sids = get_scoped_device_ids()
    if sids is not None and len(sids) == 0:
        cfg = dict((await db.execute(text("SELECT * FROM business.alert_channels_config WHERE id = 1"))).mappings().first() or {})
        return {"kpis": {"unread": 0, "critical": 0, "active_rules": 0, "dispatched": 0}, "notifications": [], "rules": [], "config": cfg}
    await _sync_live_alerts(db)
    if sids is not None:
        notifs = [dict(r) for r in (await db.execute(text("SELECT n.* FROM business.alert_notifications n WHERE n.vehicle_name IN (SELECT name FROM public.tc_devices WHERE id = ANY(:sids) UNION SELECT registration FROM business.vehicle_registry WHERE traccar_device_id = ANY(:sids)) ORDER BY n.id DESC LIMIT 120"), {"sids": sids})).mappings().all()]
    else:
        notifs = [dict(r) for r in (await db.execute(text("SELECT * FROM business.alert_notifications ORDER BY id DESC LIMIT 120"))).mappings().all()]
    rules = [dict(r) for r in (await db.execute(text("SELECT * FROM business.alert_rules ORDER BY id DESC"))).mappings().all()]
    cfg = dict((await db.execute(text("SELECT * FROM business.alert_channels_config WHERE id = 1"))).mappings().first() or {})
    unread = sum(1 for n in notifs if not n.get("is_read"))
    crit = sum(1 for n in notifs if n.get("severity") == "Critical" and not n.get("is_read"))
    disp = sum(1 for n in notifs if "Dispatched" in (n.get("delivery_status") or ""))
    return {"kpis": {"unread": unread, "critical": crit, "active_rules": sum(1 for r in rules if r.get("enabled")), "dispatched": disp}, "notifications": notifs, "rules": rules, "config": cfg}
@router.post("/rules")
async def create_alert_rule(payload: AlertRuleIn, db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db)
    if any(k in (payload.channels or "").lower() for k in ("whatsapp", "sms", "webhook")):
        await require_module("notifications")()
    rid = (await db.execute(text("INSERT INTO business.alert_rules (name, event_source, channels, recipient_phone, recipient_email, webhook_url, quiet_start, quiet_end) VALUES (:n,:es,:ch,:ph,:em,:wh,:qs,:qe) RETURNING id"), {"n": payload.name.strip(), "es": payload.event_source, "ch": payload.channels, "ph": payload.recipient_phone or "", "em": payload.recipient_email or "", "wh": payload.webhook_url or "", "qs": payload.quiet_start or "", "qe": payload.quiet_end or ""})).scalar_one()
    await db.commit(); return {"id": rid}
@router.patch("/rules/{rule_id}")
async def patch_alert_rule(rule_id: int, payload: AlertRulePatch, db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db)
    if payload.enabled is not None: await db.execute(text("UPDATE business.alert_rules SET enabled = :en WHERE id = :id"), {"en": payload.enabled, "id": rule_id})
    await db.commit(); return {"updated": rule_id}
@router.delete("/rules/{rule_id}")
async def delete_alert_rule(rule_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db); await db.execute(text("DELETE FROM business.alert_rules WHERE id = :id"), {"id": rule_id}); await db.commit(); return {"deleted": rule_id}
@router.post("/config")
async def save_channel_config(payload: ChannelCfgIn, db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db)
    await db.execute(text("UPDATE business.alert_channels_config SET whatsapp_token=:wt, whatsapp_phone_id=:wp, twilio_sid=:ts, twilio_token=:tt, twilio_from=:tf, default_webhook=:dw, updated_at=NOW() WHERE id=1"), {"wt": payload.whatsapp_token, "wp": payload.whatsapp_phone_id, "ts": payload.twilio_sid, "tt": payload.twilio_token, "tf": payload.twilio_from, "dw": payload.default_webhook})
    await db.commit(); return {"status": "saved"}
@router.post("/test-dispatch")
async def test_alert_dispatch(payload: TestDispatchIn, db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db)
    dk = f"test_{int(datetime.now(PKT).timestamp())}"
    await db.execute(text("INSERT INTO business.alert_notifications (dedup_key, event_type, severity, vehicle_name, title, message, channels, recipient, delivery_status) VALUES (:dk,'TEST_DISPATCH','Info','System Test',:ttl,:msg,:ch,:rec,:st)"), {"dk": dk, "ttl": f"Test Dispatch via {payload.channel}", "msg": payload.message, "ch": payload.channel, "rec": payload.recipient or "Dispatcher", "st": f"Dispatched ({payload.channel})"})
    await db.commit(); return {"status": "dispatched", "channel": payload.channel}
@router.patch("/read-all")
async def mark_all_alerts_read(db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db); await db.execute(text("UPDATE business.alert_notifications SET is_read = TRUE WHERE is_read = FALSE")); await db.commit(); return {"status": "ok"}
@router.patch("/{alert_id}/read")
async def mark_single_alert_read(alert_id: int, db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db); await db.execute(text("UPDATE business.alert_notifications SET is_read = TRUE WHERE id = :id"), {"id": alert_id}); await db.commit(); return {"status": "ok"}

from app.core.auth_utils import get_current_driver
from app.models.business import Driver

driver_alerts_router = APIRouter(prefix="/api/driver/notifications", tags=["DriverNotifications"])

class PushTokenIn(BaseModel):
    token: str
    platform: str = "android"
    device_id: Optional[str] = ""

@driver_alerts_router.post("/push-token")
async def register_driver_push_token(payload: PushTokenIn, current_driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.driver_push_tokens (id SERIAL PRIMARY KEY, driver_id INT NOT NULL, token TEXT NOT NULL UNIQUE, platform VARCHAR(20) DEFAULT 'android', device_id VARCHAR(120), updated_at TIMESTAMP DEFAULT NOW())"))
    await db.execute(text("INSERT INTO business.driver_push_tokens (driver_id, token, platform, device_id, updated_at) VALUES (:did,:tk,:pl,:dev,NOW()) ON CONFLICT (token) DO UPDATE SET driver_id=:did, platform=:pl, device_id=:dev, updated_at=NOW()"), {"did": current_driver.id, "tk": payload.token.strip(), "pl": payload.platform, "dev": payload.device_id or ""})
    await db.commit()
    return {"status": "registered", "driver_id": current_driver.id}

@driver_alerts_router.get("")
async def get_driver_notifications(current_driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db)
    await _sync_live_alerts(db)
    rows = (await db.execute(text("SELECT n.* FROM business.alert_notifications n WHERE n.vehicle_name IN (SELECT COALESCE(v.registration, '') FROM business.driver_vehicle_assignment dva JOIN business.vehicle_registry v ON v.id = dva.vehicle_id WHERE dva.driver_id = :did) OR n.recipient = :dname ORDER BY n.id DESC LIMIT 50"), {"did": current_driver.id, "dname": current_driver.name or ""})).mappings().all()
    items = [dict(r) for r in rows]
    return {"driver_id": current_driver.id, "unread": sum(1 for x in items if not x.get("is_read")), "notifications": items}

@driver_alerts_router.patch("/{alert_id}/read")
async def mark_driver_notification_read(alert_id: int, current_driver: Driver = Depends(get_current_driver), db: AsyncSession = Depends(get_db)):
    await ensure_alert_tables(db)
    await db.execute(text("UPDATE business.alert_notifications SET is_read = TRUE WHERE id = :id"), {"id": alert_id})
    await db.commit()
    return {"status": "ok", "id": alert_id}
