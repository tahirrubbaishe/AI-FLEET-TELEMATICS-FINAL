import time
from datetime import datetime, timezone
from fastapi import Depends, HTTPException
from sqlalchemy import text
from app.db import SessionLocal
from app.core.admin_ui import require_portal_session

MODULE_SEED = [
    ("core", "Dashboard, Live Map, Vehicles", "Core live tracking, vehicle list, and basic dashboard", "free", 0, "map-pin", 1),
    ("workshop", "Workshop Kanban, Work Orders", "Workshop job board, technician assignment, and work orders", "pro", 2000, "wrench", 2),
    ("maintenance", "Planner, Rules, PM Schedules", "Preventive maintenance rules, templates, and service schedules", "pro", 1500, "calendar-clock", 3),
    ("inspections", "DVIR, Pre/Post Inspections", "Digital vehicle inspection reports and defect workflows", "pro", 1000, "clipboard-check", 4),
    ("inventory", "Parts Inventory, Stock Movements", "Spare parts catalog, stock levels, and work order parts", "pro", 1000, "package", 5),
    ("analytics", "Reports, TCO, Fuel Analytics", "Fuel consumption, idling waste, TCO, and monthly MIS reports", "pro", 1500, "bar-chart-3", 6),
    ("compliance", "Pakistan RTA, M-Tag, E-Challans", "Compliance documents, fitness tokens, M-Tag, and E-Challan tracking", "enterprise", 3000, "shield-check", 7),
    ("ai_copilot", "RAG Chatbot, Predictive Maintenance", "AI fleet copilot, natural language SQL, and predictive alerts", "enterprise", 2500, "bot", 8),
    ("notifications", "WhatsApp, SMS, Push Alerts", "Multi-channel automated alerts via WhatsApp, SMS, and push", "enterprise", 1500, "bell-ring", 9),
    ("multiuser", "Multi-user, RBAC, Audit Logs", "Role-based team access control and activity audit trail", "advanced", 2000, "users", 10),
]
_cache = {}

def invalidate_module_cache(tenant_id: int = 1) -> None:
    _cache.pop(tenant_id, None)

async def ensure_subscription_tables(db) -> None:
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.modules (id SERIAL PRIMARY KEY, code VARCHAR(50) NOT NULL UNIQUE, name VARCHAR(100) NOT NULL, description TEXT, tier VARCHAR(20) NOT NULL, price_monthly NUMERIC(10,2) NOT NULL DEFAULT 0, icon VARCHAR(50), is_active BOOLEAN DEFAULT TRUE, display_order INTEGER DEFAULT 0)"))
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.tenant_modules (id SERIAL PRIMARY KEY, tenant_id INTEGER NOT NULL, module_code VARCHAR(50) NOT NULL, status VARCHAR(20) NOT NULL DEFAULT 'active', activated_at TIMESTAMP DEFAULT NOW(), cancelled_at TIMESTAMP, UNIQUE(tenant_id, module_code))"))
    await db.execute(text("CREATE TABLE IF NOT EXISTS business.upgrade_prompts (id SERIAL PRIMARY KEY, tenant_id INTEGER NOT NULL, module_code VARCHAR(50) NOT NULL, state VARCHAR(20) NOT NULL DEFAULT 'pending', first_shown_at TIMESTAMP, last_shown_at TIMESTAMP, dismiss_count INTEGER DEFAULT 0, deferred_until TIMESTAMP, created_at TIMESTAMP DEFAULT NOW(), UNIQUE(tenant_id, module_code))"))
    for code, name, desc, tier, price, icon, order in MODULE_SEED:
        await db.execute(text("INSERT INTO business.modules (code, name, description, tier, price_monthly, icon, display_order) VALUES (:c,:n,:d,:t,:p,:i,:o) ON CONFLICT (code) DO NOTHING"), {"c": code, "n": name, "d": desc, "t": tier, "p": price, "i": icon, "o": order})
    await db.execute(text("INSERT INTO business.tenant_modules (tenant_id, module_code, status) VALUES (1, 'core', 'active') ON CONFLICT (tenant_id, module_code) DO NOTHING"))
    await db.commit()

async def get_active_modules(tenant_id: int = 1, force: bool = False) -> set:
    now = time.time()
    hit = _cache.get(tenant_id)
    if not force and hit and (now - hit["ts"] < 30):
        return hit["mods"]
    async with SessionLocal() as db:
        await ensure_subscription_tables(db)
        rows = (await db.execute(text("SELECT module_code FROM business.tenant_modules WHERE tenant_id = :tid AND status = 'active'"), {"tid": tenant_id})).fetchall()
        mods = {r[0] for r in rows} | {"core"}
        _cache[tenant_id] = {"mods": mods, "ts": now}
        return mods

def require_module(module_code: str):
    async def _dep(_: None = Depends(require_portal_session)):
        import zlib
        from app.core.admin_ui import get_scoped_device_ids
        sids = get_scoped_device_ids()
        if sids is None:
            tid = 1
        elif not sids:
            tid = 2
        else:
            key = ",".join(str(x) for x in sorted(set(sids))).encode("utf-8")
            tid = 100000 + (zlib.crc32(key) % 1900000000)
        mods = await get_active_modules(tenant_id=tid)
        if module_code not in mods:
            raise HTTPException(status_code=403, detail=f"{module_code} module not subscribed")
        return True
    return _dep
