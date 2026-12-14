import zlib
from datetime import datetime, timedelta, timezone
from typing import Optional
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
from app.core.module_guard import ensure_subscription_tables, get_active_modules, invalidate_module_cache

subscription_router = APIRouter(prefix="/api/subscription", tags=["subscription"])

class PromptActionIn(BaseModel):
    action: str
    defer_days: int = 7

class AdminModuleUpdateIn(BaseModel):
    price_monthly: Optional[float] = None
    name: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None
@subscription_router.get("/public-catalog")
async def public_catalog():
    async with SessionLocal() as db:
        await ensure_subscription_tables(db)
        rows = (await db.execute(text("SELECT code, name, description, tier, price_monthly, icon, display_order FROM business.modules WHERE is_active = TRUE ORDER BY display_order"))).mappings().all()
        return {"currency": "PKR", "modules": [dict(r) | {"price_monthly": float(r["price_monthly"])} for r in rows], "presets": [{"code": "pro_all", "name": "Pro (All)", "price_monthly": 7000, "modules": ["core", "workshop", "maintenance", "inspections", "inventory", "analytics"]}, {"code": "enterprise_all", "name": "Enterprise (All)", "price_monthly": 14000, "modules": ["core", "workshop", "maintenance", "inspections", "inventory", "analytics", "compliance", "ai_copilot", "notifications"]}, {"code": "full_platform", "name": "Full Platform", "price_monthly": 16000, "modules": ["core", "workshop", "maintenance", "inspections", "inventory", "analytics", "compliance", "ai_copilot", "notifications", "multiuser"]}]}

@subscription_router.get("/current")
async def subscription_current(_: None = Depends(require_portal_session)):
    tid = _current_tenant_id()
    mods = sorted(await get_active_modules(tid, force=True))
    async with SessionLocal() as db:
        total = (await db.execute(text("SELECT COALESCE(SUM(m.price_monthly), 0) FROM business.modules m JOIN business.tenant_modules tm ON tm.module_code = m.code WHERE tm.tenant_id = :tid AND tm.status = 'active'"), {"tid": tid})).scalar() or 0
    nxt = (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d")
    return {"tenant_id": tid, "active_modules": mods, "monthly_total": float(total), "currency": "PKR", "next_billing_date": nxt}

@subscription_router.get("/catalog")
async def subscription_catalog(_: None = Depends(require_portal_session)):
    tid = _current_tenant_id()
    active = await get_active_modules(tid, force=True)
    async with SessionLocal() as db_p:
        pending = {r[0] for r in (await db_p.execute(text("SELECT module_code FROM business.tenant_modules WHERE tenant_id = :tid AND status = 'pending'"), {"tid": tid})).fetchall()}
    async with SessionLocal() as db:
        mods = (await db.execute(text("SELECT * FROM business.modules WHERE is_active = TRUE ORDER BY display_order"))).mappings().all()
        prompts = {r["module_code"]: dict(r) for r in (await db.execute(text("SELECT * FROM business.upgrade_prompts WHERE tenant_id = :tid"), {"tid": tid})).mappings().all()}
    out = []
    for m in mods:
        c = m["code"]
        pr = prompts.get(c, {})
        st = "active" if c in active else ("pending" if c in pending else ("locked" if pr.get("state") == "dismissed" and int(pr.get("dismiss_count") or 0) >= 3 else "available"))
        out.append({"code": c, "name": m["name"], "description": m["description"], "tier": m["tier"], "price_monthly": float(m["price_monthly"]), "icon": m["icon"], "state": st, "prompt_allowed": st == "available", "last_shown_at": pr.get("last_shown_at"), "dismiss_count": int(pr.get("dismiss_count") or 0)})
    return {"modules": out}
@subscription_router.get("/usage")
async def subscription_usage(_: None = Depends(require_portal_session)):
    async with SessionLocal() as db:
        await ensure_subscription_tables(db)
        q = lambda s: db.execute(text(s))
        veh = (await q("SELECT COUNT(*) FROM public.tc_devices")).scalar() or 0
        wo = (await q("SELECT COUNT(*) FROM business.work_orders")).scalar() or 0
        rules = (await q("SELECT COUNT(*) FROM business.planner_rules")).scalar() or 0
        dvirs = (await q("SELECT COUNT(*) FROM business.dvir")).scalar() or 0
        parts = (await q("SELECT COUNT(*) FROM business.parts_inventory")).scalar() or 0
        docs = (await q("SELECT COUNT(*) FROM business.compliance_documents")).scalar() or 0
        chats = (await q("SELECT COUNT(*) FROM business.chat_message")).scalar() or 0
        alerts = (await q("SELECT COUNT(*) FROM business.alert_notifications")).scalar() or 0
    return {"usage": {"core": {"label": "Live Vehicles", "count": veh}, "workshop": {"label": "Work Orders", "count": wo}, "maintenance": {"label": "PM Rules", "count": rules}, "inspections": {"label": "DVIR Reports", "count": dvirs}, "inventory": {"label": "Inventory Items", "count": parts}, "analytics": {"label": "Tracked Vehicles", "count": veh}, "compliance": {"label": "Compliance Docs", "count": docs}, "ai_copilot": {"label": "AI Messages", "count": chats}, "notifications": {"label": "Alerts Sent", "count": alerts}, "multiuser": {"label": "Active Tenants", "count": 1}}}

ALLOWED_PAYMENT_METHODS = {"card", "swift_wire", "payoneer", "raast", "bank_transfer", "jazzcash", "easypaisa"}

@subscription_router.post("/modules/{code}/request-payment")
async def request_module_payment(code: str, method: str = "raast", ref: str = "", _: None = Depends(require_portal_session)):
    from fastapi import HTTPException
    tid = _current_tenant_id()
    norm_method = "bank_transfer" if method.strip().lower() == "bank" else method.strip().lower()
    if norm_method not in ALLOWED_PAYMENT_METHODS:
        raise HTTPException(status_code=400, detail="Unsupported payment method")
    clean_ref = ref.strip()[:120]
    if not clean_ref:
        raise HTTPException(status_code=400, detail="Payment reference is required")
    async with SessionLocal() as db:
        await ensure_subscription_tables(db)
        price = (await db.execute(text("SELECT price_monthly FROM business.modules WHERE code = :c"), {"c": code})).scalar()
        if price is None:
            raise HTTPException(status_code=404, detail="Unknown module code")
        await db.execute(text("""
            CREATE TABLE IF NOT EXISTS business.module_payment_requests (
                id SERIAL PRIMARY KEY,
                tenant_id INTEGER NOT NULL,
                module_code VARCHAR(50) NOT NULL,
                payment_method VARCHAR(32) NOT NULL,
                reference_no VARCHAR(120) NOT NULL,
                amount_pkr NUMERIC(12, 2) NOT NULL DEFAULT 0,
                status VARCHAR(24) NOT NULL DEFAULT 'pending',
                created_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
        """))
        await db.execute(text("""
            INSERT INTO business.module_payment_requests (tenant_id, module_code, payment_method, reference_no, amount_pkr, status)
            VALUES (:tid, :c, :m, :r, :amt, 'pending')
        """), {"tid": tid, "c": code, "m": norm_method, "r": clean_ref, "amt": price})
        await db.execute(text("INSERT INTO business.tenant_modules (tenant_id, module_code, status) VALUES (:tid, :c, 'pending') ON CONFLICT (tenant_id, module_code) DO UPDATE SET status = CASE WHEN business.tenant_modules.status = 'active' THEN 'active' ELSE 'pending' END"), {"tid": tid, "c": code})
        await db.commit()
    return {"ok": True, "module_code": code, "payment_method": norm_method, "reference_no": clean_ref, "amount_pkr": float(price), "status": "pending"}

@subscription_router.post("/modules/{code}/activate")
async def activate_module(code: str, _: None = Depends(require_portal_session)):
    from fastapi import HTTPException
    from app.core.admin_ui import get_scoped_device_ids
    if get_scoped_device_ids() is not None:
        raise HTTPException(status_code=403, detail='Admin only')
    async with SessionLocal() as db:
        await ensure_subscription_tables(db)
        exists = (await db.execute(text("SELECT 1 FROM business.modules WHERE code = :c"), {"c": code})).scalar()
        if not exists: raise HTTPException(404, "Unknown module code")
        await db.execute(text("INSERT INTO business.tenant_modules (tenant_id, module_code, status, activated_at, cancelled_at) VALUES (1, :c, 'active', NOW(), NULL) ON CONFLICT (tenant_id, module_code) DO UPDATE SET status = 'active', activated_at = NOW(), cancelled_at = NULL"), {"c": code})
        await db.execute(text("INSERT INTO business.upgrade_prompts (tenant_id, module_code, state) VALUES (1, :c, 'accepted') ON CONFLICT (tenant_id, module_code) DO UPDATE SET state = 'accepted'"), {"c": code})
        await db.commit()
    invalidate_module_cache(1)
    return await subscription_current()

@subscription_router.post("/modules/{code}/cancel")
async def cancel_module(code: str, _: None = Depends(require_portal_session)):
    from fastapi import HTTPException
    from app.core.admin_ui import get_scoped_device_ids
    if get_scoped_device_ids() is not None:
        raise HTTPException(status_code=403, detail='Admin only')
    if code == "core": raise HTTPException(400, "Core module cannot be cancelled")
    async with SessionLocal() as db:
        await db.execute(text("UPDATE business.tenant_modules SET status = 'cancelled', cancelled_at = NOW() WHERE tenant_id = 1 AND module_code = :c"), {"c": code})
        await db.commit()
    invalidate_module_cache(1)
    return await subscription_current()

@subscription_router.get("/prompts/next")
async def next_prompt(_: None = Depends(require_portal_session)):
    active = await get_active_modules(1, force=True)
    async with SessionLocal() as db_p:
        pending = {r[0] for r in (await db_p.execute(text("SELECT module_code FROM business.tenant_modules WHERE tenant_id = 1 AND status = 'pending'"))).fetchall()}
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with SessionLocal() as db:
        mods = (await db.execute(text("SELECT * FROM business.modules WHERE is_active = TRUE ORDER BY display_order"))).mappings().all()
        for m in mods:
            c = m["code"]
            if c in active: continue
            pr = (await db.execute(text("SELECT * FROM business.upgrade_prompts WHERE tenant_id = 1 AND module_code = :c"), {"c": c})).mappings().first()
            if not pr:
                await db.execute(text("INSERT INTO business.upgrade_prompts (tenant_id, module_code, state, first_shown_at, last_shown_at) VALUES (1, :c, 'shown', :now, :now)"), {"c": c, "now": now})
                await db.commit()
                return {"module_code": c, "title": f"Unlock {m['name']}", "message": f"{m['description']} for {int(m['price_monthly']):,} PKR/month.", "price_monthly": float(m["price_monthly"]), "actions": ["accept", "later", "dismiss"]}
            if pr["state"] == "dismissed" and int(pr["dismiss_count"] or 0) >= 3: continue
            if pr["state"] == "dismissed" and pr["last_shown_at"] and (now - pr["last_shown_at"]).days < 30: continue
            if pr["state"] == "deferred" and pr["deferred_until"] and pr["deferred_until"] > now: continue
            if pr["last_shown_at"] and (now - pr["last_shown_at"]).total_seconds() < 86400: continue
            await db.execute(text("UPDATE business.upgrade_prompts SET state = 'shown', last_shown_at = :now WHERE id = :id"), {"now": now, "id": pr["id"]})
            await db.commit()
            return {"module_code": c, "title": f"Unlock {m['name']}", "message": f"{m['description']} for {int(m['price_monthly']):,} PKR/month.", "price_monthly": float(m["price_monthly"]), "actions": ["accept", "later", "dismiss"]}
    return None

@subscription_router.post("/prompts/{code}/respond")
async def respond_prompt(code: str, body: PromptActionIn, _: None = Depends(require_portal_session)):
    act = body.action.lower().strip()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    async with SessionLocal() as db:
        await ensure_subscription_tables(db)
        if act == "accept":
            await db.execute(text("INSERT INTO business.upgrade_prompts (tenant_id, module_code, state, last_shown_at) VALUES (1, :c, 'accepted', :now) ON CONFLICT (tenant_id, module_code) DO UPDATE SET state = 'accepted', last_shown_at = :now"), {"c": code, "now": now})
        elif act == "later":
            du = now + timedelta(days=max(1, body.defer_days))
            await db.execute(text("INSERT INTO business.upgrade_prompts (tenant_id, module_code, state, last_shown_at, deferred_until) VALUES (1, :c, 'deferred', :now, :du) ON CONFLICT (tenant_id, module_code) DO UPDATE SET state = 'deferred', last_shown_at = :now, deferred_until = :du"), {"c": code, "now": now, "du": du})
        elif act == "dismiss":
            await db.execute(text("INSERT INTO business.upgrade_prompts (tenant_id, module_code, state, last_shown_at, dismiss_count) VALUES (1, :c, 'dismissed', :now, 1) ON CONFLICT (tenant_id, module_code) DO UPDATE SET state = 'dismissed', last_shown_at = :now, dismiss_count = business.upgrade_prompts.dismiss_count + 1"), {"c": code, "now": now})
        else:
            raise HTTPException(400, "Invalid action")
        await db.commit()
    return {"ok": True, "module_code": code, "action": act}

@subscription_router.post("/prompts/{code}/reset")
async def reset_prompt(code: str, _: None = Depends(require_portal_session)):
    async with SessionLocal() as db:
        await db.execute(text("DELETE FROM business.upgrade_prompts WHERE tenant_id = 1 AND module_code = :c"), {"c": code})
        await db.commit()
    return {"ok": True, "module_code": code}

@subscription_router.patch("/admin/modules/{code}")
async def admin_update_module(code: str, body: AdminModuleUpdateIn, _: None = Depends(require_portal_session)):
    from fastapi import HTTPException
    from app.core.admin_ui import get_scoped_device_ids
    if get_scoped_device_ids() is not None:
        raise HTTPException(status_code=403, detail='Admin only')
    async with SessionLocal() as db:
        if body.price_monthly is not None:
            await db.execute(text("UPDATE business.modules SET price_monthly = :p WHERE code = :c"), {"p": body.price_monthly, "c": code})
        if body.name is not None:
            await db.execute(text("UPDATE business.modules SET name = :n WHERE code = :c"), {"n": body.name, "c": code})
        if body.description is not None:
            await db.execute(text("UPDATE business.modules SET description = :d WHERE code = :c"), {"d": body.description, "c": code})
        if body.is_active is not None:
            await db.execute(text("UPDATE business.modules SET is_active = :a WHERE code = :c"), {"a": body.is_active, "c": code})
        await db.commit()
    return {"ok": True, "code": code}


def _env_map() -> dict[str, str]:
    import os
    from pathlib import Path
    vals: dict[str, str] = {}
    env_file = Path(".env")
    if env_file.is_file():
        for raw in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    for k, v in os.environ.items():
        if k.startswith("PAY_"):
            vals[k] = v.strip()
    return vals

@subscription_router.get("/payment-instructions")
async def payment_instructions():
    e = _env_map()
    title = e.get("PAY_ACCOUNT_TITLE", "")
    methods = {
        "card": {
            "label": "Visa / Mastercard",
            "account_title": title,
            "primary": e.get("PAY_CARD_NOTE", ""),
            "secondary": "No hosted card gateway linked yet; modules stay pending until verified.",
        },
        "swift_wire": {
            "label": "SWIFT / Wire",
            "account_title": title,
            "primary": e.get("PAY_IBAN", ""),
            "secondary": ("SWIFT: " + e["PAY_SWIFT_CODE"]) if e.get("PAY_SWIFT_CODE") else "",
        },
        "payoneer": {
            "label": "Payoneer",
            "account_title": title,
            "primary": e.get("PAY_PAYONEER_EMAIL", ""),
            "secondary": "",
        },
        "raast": {
            "label": "Raast",
            "account_title": title,
            "primary": e.get("PAY_RAAST_ID", ""),
            "secondary": e.get("PAY_BANK_NAME", ""),
        },
        "bank_transfer": {
            "label": "Bank Transfer (IBFT)",
            "account_title": title,
            "primary": e.get("PAY_IBAN", ""),
            "secondary": e.get("PAY_BANK_NAME", ""),
        },
        "jazzcash": {
            "label": "JazzCash",
            "account_title": title,
            "primary": e.get("PAY_JAZZCASH_ACCOUNT", ""),
            "secondary": "",
        },
        "easypaisa": {
            "label": "EasyPaisa",
            "account_title": title,
            "primary": e.get("PAY_EASYPAISA_ACCOUNT", ""),
            "secondary": "",
        },
    }
    for m in methods.values():
        m["configured"] = bool(m["primary"])
    return {"methods": methods}
