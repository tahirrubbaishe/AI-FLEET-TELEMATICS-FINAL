import base64, json, secrets, zlib
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from app.db import SessionLocal
from app.core.admin_ui import require_portal_session, get_scoped_device_ids

def _current_tenant_id() -> int:
    sids = get_scoped_device_ids()
    if sids is None:
        return 1
    if not sids:
        return 2
    key = ",".join(str(x) for x in sorted(set(sids))).encode("utf-8")
    return 100000 + (zlib.crc32(key) % 1900000000)


settings_router = APIRouter(prefix="/api/settings", tags=["settings"])

DEFAULT_SETTINGS = {
    "company_name": "Fleet AI Telematics", "company_ntn": "", "company_logo": "",
    "currency": "PKR", "timezone": "Asia/Karachi", "distance_unit": "km", "fuel_unit": "liters",
    "auto_refresh": True, "refresh_interval": 30, "quiet_hours": False,
    "quiet_start": "22:00", "quiet_end": "07:00", "speed_limit": 100, "idle_threshold": 10,
    "fuel_drop_pct": 8, "max_shift_hours": 10, "map_zoom": 12, "map_lat": 24.8607, "map_lng": 67.0011,
    "map_cluster": True, "map_labels": True, "map_traffic": False, "auto_sync": True,
    "sync_interval": 30, "ai_enabled": True, "ai_style": "concise", "webhook_url": "", "api_key": "",
}
class SettingsPatchIn(BaseModel):
    updates: Dict[str, Any]
    section: str = "general"

class LogoUploadIn(BaseModel):
    data_url: str

async def ensure_settings_tables(db, tid: int = 1) -> None:
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.portal_settings (tenant_id INT PRIMARY KEY, data_json TEXT NOT NULL, updated_at TIMESTAMP DEFAULT NOW())"))
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.settings_audit_log (id SERIAL PRIMARY KEY, tenant_id INT NOT NULL DEFAULT 1, section VARCHAR(50), summary TEXT, created_at TIMESTAMP DEFAULT NOW())"))
    await db.execute(text("INSERT INTO business.portal_settings (tenant_id, data_json) VALUES (:tid, :d) ON CONFLICT (tenant_id) DO NOTHING"), {"tid": tid, "d": json.dumps(DEFAULT_SETTINGS)})
    await db.commit()

@settings_router.get("")
async def get_settings(_: None = Depends(require_portal_session)):
    tid = _current_tenant_id()
    async with SessionLocal() as db:
        await ensure_settings_tables(db, tid)
        raw = (await db.execute(text("SELECT data_json FROM business.portal_settings WHERE tenant_id = :tid"), {"tid": tid})).scalar() or "{}"
        logs = (await db.execute(text("SELECT id, section, summary, created_at FROM business.settings_audit_log WHERE tenant_id = :tid ORDER BY id DESC LIMIT 12"), {"tid": tid})).mappings().all()
    merged = {**DEFAULT_SETTINGS, **json.loads(raw)}
    return {"settings": merged, "audit_log": [dict(r) for r in logs]}

@settings_router.put("")
async def save_settings(body: SettingsPatchIn, _: None = Depends(require_portal_session)):
    tid = _current_tenant_id()
    async with SessionLocal() as db:
        await ensure_settings_tables(db, tid)
        raw = (await db.execute(text("SELECT data_json FROM business.portal_settings WHERE tenant_id = :tid"), {"tid": tid})).scalar() or "{}"
        merged = {**DEFAULT_SETTINGS, **json.loads(raw), **body.updates}
        await db.execute(text("UPDATE business.portal_settings SET data_json = :d, updated_at = NOW() WHERE tenant_id = :tid"), {"tid": tid, "d": json.dumps(merged)})
        keys = ", ".join(list(body.updates.keys())[:6])
        await db.execute(text("INSERT INTO business.settings_audit_log (tenant_id, section, summary) VALUES (:tid, :s, :m)"), {"tid": tid, "s": body.section, "m": f"Updated: {keys}"})
        await db.commit()
    return {"ok": True, "settings": merged}

@settings_router.post("/logo")
async def upload_logo(body: LogoUploadIn, _: None = Depends(require_portal_session)):
    if not body.data_url.startswith("data:image/") or len(body.data_url) > 350000:
        raise HTTPException(400, "Invalid image or file larger than 250KB")
    return await save_settings(SettingsPatchIn(updates={"company_logo": body.data_url}, section="branding"))

@settings_router.post("/api-key")
async def rotate_api_key(_: None = Depends(require_portal_session)):
    tok = "ft_live_" + secrets.token_hex(18)
    return await save_settings(SettingsPatchIn(updates={"api_key": tok}, section="integrations"))
