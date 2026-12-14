import time
from datetime import datetime, timezone
from typing import Optional
from fastapi import Depends, HTTPException
from sqlalchemy import text
from app.db import SessionLocal
from app.core.admin_ui import require_portal_session

TIER_RANK = {"free": 0, "pro": 1, "enterprise": 2}

PLAN_CATALOG = {
    "free": {
        "name": "Starter (Free)",
        "price_pkr": 0,
        "price_usd": 0,
        "vehicle_limit": 5,
        "driver_limit": 2,
        "polygon_limit": 2,
        "ai_queries_limit": 20,
        "share_links_limit": 0,
        "team_users_limit": 1,
        "history_days": 7,
    },
    "pro": {
        "name": "Pro (Growth Fleets)",
        "price_pkr": 1500,
        "price_usd": 12,
        "vehicle_limit": -1,
        "driver_limit": -1,
        "polygon_limit": -1,
        "ai_queries_limit": 500,
        "share_links_limit": 50,
        "team_users_limit": 5,
        "history_days": 90,
    },
    "enterprise": {
        "name": "Enterprise (Unlimited)",
        "price_pkr": 0,
        "price_usd": 0,
        "vehicle_limit": -1,
        "driver_limit": -1,
        "polygon_limit": -1,
        "ai_queries_limit": -1,
        "share_links_limit": -1,
        "team_users_limit": -1,
        "history_days": -1,
    },
}

_cache = {"data": None, "ts": 0.0}

def invalidate_plan_cache() -> None:
    _cache["data"] = None
    _cache["ts"] = 0.0

async def ensure_billing_tables(db) -> None:
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS business.organization_subscriptions (
            id SERIAL PRIMARY KEY,
            org_key VARCHAR(64) UNIQUE NOT NULL DEFAULT 'default',
            plan_tier VARCHAR(32) NOT NULL DEFAULT 'free',
            billing_currency VARCHAR(8) NOT NULL DEFAULT 'PKR',
            vehicle_limit INT NOT NULL DEFAULT 5,
            driver_limit INT NOT NULL DEFAULT 2,
            polygon_limit INT NOT NULL DEFAULT 2,
            ai_queries_used INT NOT NULL DEFAULT 0,
            ai_queries_limit INT NOT NULL DEFAULT 20,
            share_links_used INT NOT NULL DEFAULT 0,
            share_links_limit INT NOT NULL DEFAULT 0,
            team_users_limit INT NOT NULL DEFAULT 1,
            usage_month VARCHAR(16) NOT NULL DEFAULT '',
            status VARCHAR(32) NOT NULL DEFAULT 'active',
            expires_at TIMESTAMPTZ NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS business.subscription_invoices (
            id SERIAL PRIMARY KEY,
            org_key VARCHAR(64) NOT NULL DEFAULT 'default',
            target_tier VARCHAR(32) NOT NULL,
            vehicle_count INT NOT NULL DEFAULT 1,
            currency VARCHAR(8) NOT NULL DEFAULT 'PKR',
            amount NUMERIC(12, 2) NOT NULL DEFAULT 0,
            payment_method VARCHAR(32) NOT NULL,
            reference_no VARCHAR(128) NULL,
            notes TEXT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'pending',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            verified_at TIMESTAMPTZ NULL
        )
    """))
    ym = datetime.now(timezone.utc).strftime("%Y-%m")
    await db.execute(text("""
        INSERT INTO business.organization_subscriptions (org_key, plan_tier, usage_month)
        VALUES ('default', 'free', :ym)
        ON CONFLICT (org_key) DO NOTHING
    """), {"ym": ym})
    await db.commit()

async def get_active_subscription(force_refresh: bool = False) -> dict:
    now = time.time()
    if not force_refresh and _cache["data"] and (now - _cache["ts"] < 30):
        return _cache["data"]
    async with SessionLocal() as db:
        await ensure_billing_tables(db)
        ym = datetime.now(timezone.utc).strftime("%Y-%m")
        row = (await db.execute(text(
            "SELECT * FROM business.organization_subscriptions WHERE org_key = 'default'"
        ))).mappings().first()
        sub = dict(row)
        if sub.get("usage_month") != ym:
            await db.execute(text("""
                UPDATE business.organization_subscriptions
                SET ai_queries_used = 0, share_links_used = 0, usage_month = :ym
                WHERE org_key = 'default'
            """), {"ym": ym})
            await db.commit()
            sub["ai_queries_used"] = 0
            sub["share_links_used"] = 0
            sub["usage_month"] = ym
        if sub.get("expires_at") and sub["plan_tier"] != "free":
            if sub["expires_at"] < datetime.now(timezone.utc):
                free_cfg = PLAN_CATALOG["free"]
                await db.execute(text("""
                    UPDATE business.organization_subscriptions
                    SET plan_tier='free', status='expired',
                        vehicle_limit=:vl, driver_limit=:dl, polygon_limit=:pl,
                        ai_queries_limit=:al, share_links_limit=:sl, team_users_limit=:tl
                    WHERE org_key='default'
                """), {
                    "vl": free_cfg["vehicle_limit"], "dl": free_cfg["driver_limit"],
                    "pl": free_cfg["polygon_limit"], "al": free_cfg["ai_queries_limit"],
                    "sl": free_cfg["share_links_limit"], "tl": free_cfg["team_users_limit"],
                })
                await db.commit()
                sub["plan_tier"] = "free"
                sub["status"] = "expired"
        _cache["data"] = sub
        _cache["ts"] = now
        return sub

def require_plan(min_tier: str, feature_label: str = ""):
    async def _guard(_: None = Depends(require_portal_session)):
        sub = await get_active_subscription()
        cur = sub.get("plan_tier", "free")
        if TIER_RANK.get(cur, 0) < TIER_RANK.get(min_tier, 1):
            raise HTTPException(
                status_code=402,
                detail={
                    "code": "UPGRADE_REQUIRED",
                    "current_plan": cur,
                    "required_plan": min_tier,
                    "feature": feature_label or min_tier.upper(),
                    "message": f"Upgrade to {min_tier.upper()} to unlock {feature_label or 'this feature'}.",
                },
            )
        return sub
    return _guard

async def check_and_increment_quota(metric: str, current_count: Optional[int] = None) -> dict:
    sub = await get_active_subscription(force_refresh=True)
    limit_col = f"{metric}_limit"
    limit_val = int(sub.get(limit_col, 0))
    if limit_val < 0:
        return sub
    if current_count is not None:
        if current_count >= limit_val:
            raise HTTPException(
                status_code=402,
                detail={
                    "code": "QUOTA_EXCEEDED",
                    "metric": metric,
                    "used": current_count,
                    "limit": limit_val,
                    "current_plan": sub.get("plan_tier", "free"),
                    "required_plan": "pro",
                    "message": f"Plan limit reached ({current_count}/{limit_val} {metric}). Upgrade to Pro.",
                },
            )
        return sub
    used_col = f"{metric}_used"
    used_val = int(sub.get(used_col, 0))
    if used_val >= limit_val:
        raise HTTPException(
            status_code=402,
            detail={
                "code": "QUOTA_EXCEEDED",
                "metric": metric,
                "used": used_val,
                "limit": limit_val,
                "current_plan": sub.get("plan_tier", "free"),
                "required_plan": "pro",
                "message": f"Monthly {metric} quota reached ({used_val}/{limit_val}). Upgrade to Pro.",
            },
        )
    async with SessionLocal() as db:
        await db.execute(text(
            f"UPDATE business.organization_subscriptions SET {used_col} = {used_col} + 1 WHERE org_key = 'default'"
        ))
        await db.commit()
    invalidate_plan_cache()
    return sub
