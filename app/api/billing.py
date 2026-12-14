import os
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from app.db import SessionLocal
from app.core.admin_ui import require_portal_session
from app.core.plan_guard import (
    PLAN_CATALOG,
    get_active_subscription,
    invalidate_plan_cache,
)

billing_router = APIRouter(prefix="/api/billing", tags=["billing"])

class CheckoutRequest(BaseModel):
    target_tier: str
    vehicle_count: int = 5
    currency: str = "PKR"
    payment_method: str
    reference_no: Optional[str] = None
    notes: Optional[str] = None

class AdminPlanUpdate(BaseModel):
    plan_tier: str
    days: int = 30
    billing_currency: str = "PKR"
    invoice_id: Optional[int] = None

@billing_router.get("/me")
async def billing_overview(_: None = Depends(require_portal_session)):
    sub = await get_active_subscription(force_refresh=True)
    async with SessionLocal() as db:
        poly_cnt = (await db.execute(text("SELECT COUNT(*) FROM business.fleet_polygons"))).scalar() or 0
        drv_cnt = (await db.execute(text("SELECT COUNT(*) FROM business.driver"))).scalar() or 0
        veh_cnt = (await db.execute(text("SELECT COUNT(*) FROM public.tc_devices"))).scalar() or 0
        invs = (await db.execute(text(
            "SELECT * FROM business.subscription_invoices ORDER BY id DESC LIMIT 15"
        ))).mappings().all()
    return {
        "subscription": sub,
        "catalog": PLAN_CATALOG,
        "usage": {
            "vehicles": veh_cnt,
            "drivers": drv_cnt,
            "polygons": poly_cnt,
            "ai_queries": sub.get("ai_queries_used", 0),
            "share_links": sub.get("share_links_used", 0),
        },
        "payment_gateways": {
            "stripe_enabled": bool(os.getenv("STRIPE_SECRET_KEY")),
            "jazzcash_account": os.getenv("JAZZCASH_MERCHANT_ACCOUNT", "0300-XXXXXXX (Fleet AI)"),
            "easypaisa_account": os.getenv("EASYPAISA_MERCHANT_ACCOUNT", "0345-XXXXXXX (Fleet AI)"),
            "bank_details": os.getenv("BANK_TRANSFER_DETAILS", "Meezan Bank | PK00MEZN0000000000000000 | Fleet AI Enterprise"),
        },
        "invoices": [dict(r) for r in invs],
    }

@billing_router.post("/checkout")
async def create_checkout(req: CheckoutRequest, _: None = Depends(require_portal_session)):
    tier = req.target_tier.lower().strip()
    if tier not in ("pro", "enterprise"):
        raise HTTPException(status_code=400, detail="Invalid paid tier")
    cur = req.currency.upper().strip()
    vehs = max(1, int(req.vehicle_count))
    unit = 1500 if cur == "PKR" else 12
    amount = 0 if tier == "enterprise" else (unit * vehs)

    async with SessionLocal() as db:
        row = (await db.execute(text("""
            INSERT INTO business.subscription_invoices
            (org_key, target_tier, vehicle_count, currency, amount, payment_method, reference_no, notes, status)
            VALUES ('default', :tier, :vc, :cur, :amt, :pm, :ref, :notes, 'pending')
            RETURNING *
        """), {
            "tier": tier, "vc": vehs, "cur": cur, "amt": amount,
            "pm": req.payment_method, "ref": req.reference_no, "notes": req.notes
        })).mappings().first()
        await db.commit()
    return {
        "ok": True,
        "invoice": dict(row),
        "message": "Payment request recorded. Approve in Billing Admin or complete Stripe checkout to activate immediately.",
    }

@billing_router.post("/admin/activate")
async def activate_plan(req: AdminPlanUpdate, _: None = Depends(require_portal_session)):
    from fastapi import HTTPException
    from app.core.admin_ui import get_scoped_device_ids
    if get_scoped_device_ids() is not None:
        raise HTTPException(status_code=403, detail='Admin only')
    tier = req.plan_tier.lower().strip()
    if tier not in PLAN_CATALOG:
        raise HTTPException(status_code=400, detail="Unknown plan tier")
    cfg = PLAN_CATALOG[tier]
    exp = None if tier == "free" else (datetime.now(timezone.utc) + timedelta(days=max(1, req.days)))
    async with SessionLocal() as db:
        await db.execute(text("""
            UPDATE business.organization_subscriptions
            SET plan_tier = :tier,
                billing_currency = :cur,
                vehicle_limit = :vl,
                driver_limit = :dl,
                polygon_limit = :pl,
                ai_queries_limit = :al,
                share_links_limit = :sl,
                team_users_limit = :tl,
                status = 'active',
                expires_at = :exp,
                updated_at = NOW()
            WHERE org_key = 'default'
        """), {
            "tier": tier, "cur": req.billing_currency.upper(),
            "vl": cfg["vehicle_limit"], "dl": cfg["driver_limit"],
            "pl": cfg["polygon_limit"], "al": cfg["ai_queries_limit"],
            "sl": cfg["share_links_limit"], "tl": cfg["team_users_limit"],
            "exp": exp,
        })
        if req.invoice_id:
            await db.execute(text("""
                UPDATE business.subscription_invoices
                SET status = 'paid', verified_at = NOW()
                WHERE id = :iid
            """), {"iid": req.invoice_id})
        await db.commit()
    invalidate_plan_cache()
    sub = await get_active_subscription(force_refresh=True)
    return {"ok": True, "subscription": sub}
