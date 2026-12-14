"""Dev-grade login gate for the restored admin portal (Phase C6).

This is a deliberately separate authority from the driver API. The session token here is an
opaque random string kept in process memory, NOT a JWT signed with `JWT_SECRET_KEY`.
`decode_access_token` does not check `typ`, so a portal token minted with the shared secret
would also be accepted by every driver endpoint; keeping the two systems disjoint means a
portal session can only reach the admin-portal routes and a driver JWT cannot reach these.

Unverified by design: tokens are lost on restart, there is no logout, no expiry and no rate
limiting on the login attempt itself. Real admin authentication is owed before this is exposed
to anything other than the owner's own browser.
"""

import hmac
import logging
import secrets
from collections import OrderedDict
from contextvars import ContextVar
_scoped_ids_var: ContextVar[list[int] | None] = ContextVar('scoped_ids', default=None)
def get_scoped_device_ids() -> list[int] | None:
    v = _scoped_ids_var.get()
    return v.get('sids') if isinstance(v, dict) else v

from fastapi import Header, HTTPException

from app.core.config import settings

log = logging.getLogger(__name__)

MAX_SESSIONS = 64
_tokens: OrderedDict[str, None] = OrderedDict()


def is_configured() -> bool:
    return bool(settings.admin_ui_email and settings.admin_ui_password)


async def authenticate(email: str, password: str, traccar=None) -> str:
    """Return a fresh session token, or raise 401/503. Never logs credential material."""
    if not is_configured():
        log.error("ADMIN_UI_EMAIL/ADMIN_UI_PASSWORD are not configured; portal login is disabled")
        raise HTTPException(status_code=503, detail="Admin portal login is not configured")

    scoped_list, u_name, u_role, u_id = None, None, 'ADMIN', None
    email_ok = hmac.compare_digest(
        email.strip().lower(), settings.admin_ui_email.strip().lower()
    )
    password_ok = hmac.compare_digest(password, settings.admin_ui_password)
    if not (email_ok and password_ok):
        try:
            from sqlalchemy import text
            from app.db import SessionLocal
            from app.core.security import verify_password
            async with SessionLocal() as db:
                row = (await db.execute(text("SELECT password_hash, assigned_device_ids, full_name, role, id FROM business.portal_users WHERE lower(email) = :e AND is_active = TRUE"), {"e": email.strip().lower()})).first()
            if row and verify_password(password, row[0]):
                clean_em = email.strip().lower()
                if traccar is not None and clean_em != "demo.manager@a-telematics.com":
                    try:
                        if await traccar.find_user_by_email(clean_em) is None:
                            async with SessionLocal() as db2:
                                await db2.execute(text("UPDATE business.portal_users SET is_active = FALSE WHERE lower(email) = :e"), {"e": clean_em})
                                await db2.commit()
                            log.warning("[ADMIN_UI] Deactivated portal user deleted in Traccar: %s", clean_em)
                            raise HTTPException(status_code=401, detail="Invalid email or password")
                    except HTTPException:
                        raise
                    except Exception as tc_exc:
                        log.warning("[ADMIN_UI] Traccar login check skipped: %s", tc_exc)
                email_ok = password_ok = True
                scoped_list = [int(x) for x in row[1]] if row[1] is not None else None; u_name = row[2] or 'Demo Fleet Manager'; u_role = (row[3] or 'MANAGER').upper(); u_id = int(row[4]) if len(row) > 4 and row[4] is not None else None
        except Exception as exc:
            log.warning("[ADMIN_UI] portal_users lookup error: %s", exc)
    if not (email_ok and password_ok):
        # One response for both failure kinds so the endpoint cannot confirm which half was right.
        log.warning("[ADMIN_UI] login rejected")
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = secrets.token_urlsafe(32)
    _tokens[token] = {'sids': scoped_list, 'name': u_name, 'role': u_role, 'user_id': u_id, 'email': email.strip().lower()}
    while len(_tokens) > MAX_SESSIONS:
        _tokens.popitem(last=False)
    log.info("[ADMIN_UI] login ok session_count=%s", len(_tokens))
    return token




async def register_portal_user(full_name: str, email: str, password: str, traccar=None) -> str:
    """Option B Saga: create matching user in Traccar (tc_users) and business.portal_users."""
    if not is_configured():
        raise HTTPException(status_code=503, detail="Admin portal registration is not configured")

    clean_name = (full_name or "").strip()
    clean_email = (email or "").strip().lower()
    if len(clean_name) < 2:
        raise HTTPException(status_code=400, detail="Please enter your full name (at least 2 characters)")
    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid corporate email address")
    if len(password or "") < 6:
        raise HTTPException(status_code=400, detail="Security key must be at least 6 characters")
    if len((password or "").encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="Security key cannot exceed 72 bytes")
    if hmac.compare_digest(clean_email, settings.admin_ui_email.strip().lower()):
        raise HTTPException(status_code=409, detail="An account with this email already exists")

    from sqlalchemy import text
    from app.db import SessionLocal
    from app.core.security import hash_password
    from app.services.traccar_client import TraccarError

    pw_hash = hash_password(password)

    # 1. Local portal_users duplicate check first
    async with SessionLocal() as db:
        existing = (
            await db.execute(
                text("SELECT 1 FROM business.portal_users WHERE lower(email) = :e"),
                {"e": clean_email},
            )
        ).first()
        if existing:
            raise HTTPException(status_code=409, detail="An account with this email already exists")

        # 2. Upstream Traccar duplicate check
        if traccar is not None:
            try:
                if await traccar.find_user_by_email(clean_email) is not None:
                    raise HTTPException(status_code=409, detail="Email is already registered in Traccar")
            except HTTPException:
                raise
            except TraccarError as exc:
                log.error("[ADMIN_UI] Traccar user lookup failed: %s", exc)
                raise HTTPException(status_code=502, detail="Tracking engine unavailable during registration")

        # 3. Create user in Traccar (tc_users) with unlimited deviceLimit (-1) for portal managers
        tc_user = None
        if traccar is not None:
            try:
                tc_user = await traccar.create_user(
                    name=clean_name,
                    email=clean_email,
                    password=password,
                    readonly=False,
                    device_limit=-1,
                )
                log.info("[ADMIN_UI] Traccar portal user created id=%s email=%s", tc_user.get("id") if tc_user else None, clean_email)
            except TraccarError as exc:
                log.error("[ADMIN_UI] Traccar user creation failed: %s", exc)
                raise HTTPException(status_code=502, detail="Could not provision account on tracking engine")

        # 4. Insert into business.portal_users (with Saga compensation if DB insert fails)
        try:
            await db.execute(
                text(
                    "INSERT INTO business.portal_users (email, password_hash, full_name, role, assigned_device_ids, is_active) "
                    "VALUES (:e, :h, :n, 'MANAGER', CAST(:sids AS jsonb), TRUE)"
                ),
                {"e": clean_email, "h": pw_hash, "n": clean_name, "sids": "[]"},
            )
            await db.commit()
        except Exception as exc:
            await db.rollback()
            if traccar is not None and tc_user and tc_user.get("id") is not None:
                try:
                    await traccar.delete_user(int(tc_user["id"]))
                    log.warning("[ADMIN_UI] Compensated Traccar user id=%s after DB failure", tc_user["id"])
                except Exception as comp_exc:
                    log.error("[ADMIN_UI] Compensation delete_user failed id=%s: %s", tc_user["id"], comp_exc)
            log.error("[ADMIN_UI] portal_users insert failed: %s", exc)
            raise HTTPException(status_code=500, detail="Could not save portal account")

    token = secrets.token_urlsafe(32)
    _tokens[token] = {
        "sids": [],
        "name": clean_name,
        "role": "MANAGER",
        "email": clean_email, "traccar_user_id": tc_user.get("id") if isinstance(tc_user, dict) else None,
    }
    while len(_tokens) > MAX_SESSIONS:
        _tokens.popitem(last=False)
    log.info("[ADMIN_UI] Option B registration ok email=%s session_count=%s", clean_email, len(_tokens))
    return token



async def bind_device_to_current_user(db, device_id: int | None, traccar=None) -> None:
    if not device_id: return
    ctx = _scoped_ids_var.get()
    if not isinstance(ctx, dict): return
    sids, uid = ctx.get('sids'), ctx.get('user_id')
    if sids is None or uid is None: return
    did = int(device_id)
    if did not in sids:
        sids.append(did)
        from sqlalchemy import text; import json
        await db.execute(text('UPDATE business.portal_users SET assigned_device_ids = CAST(:sids AS jsonb) WHERE id = :uid'), {'sids': json.dumps(sids), 'uid': int(uid)})
        await db.commit()

    if traccar is not None and ctx.get("email"):
        try:
            tc_u = await traccar.find_user_by_email(ctx["email"])
            if tc_u and tc_u.get("id") is not None:
                await traccar.link_permission(int(tc_u["id"]), int(device_id))
                log.info("[ADMIN_UI] Synced Traccar tc_user_device user=%s device=%s", tc_u["id"], device_id)
        except Exception as exc:
            log.warning("[ADMIN_UI] Traccar permission sync skipped: %s", exc)


def revoke_portal_sessions_for_email(email: str) -> int:
    target = (email or "").strip().lower()
    dead = [k for k, v in _tokens.items() if isinstance(v, dict) and (v.get("email") or "").lower() == target]
    for k in dead:
        _tokens.pop(k, None)
    return len(dead)

def portal_name(token: str | None = None) -> str:
    meta = _tokens.get(token or '')
    if isinstance(meta, dict) and meta.get('name'): return meta['name']
    return settings.admin_ui_name or 'Administrator'

def portal_role(token: str | None = None) -> str:
    meta = _tokens.get(token or '')
    return meta['role'] if isinstance(meta, dict) and meta.get('role') else 'ADMIN'


async def require_portal_session(authorization: str | None = Header(default=None)) -> None:
    if not is_configured():
        raise HTTPException(status_code=503, detail="Admin portal login is not configured")

    scheme, _, value = (authorization or "").partition(" ")
    tok = value.strip()
    if scheme.lower() != "bearer" or not tok or tok not in _tokens:
        raise HTTPException(status_code=401, detail="Invalid admin session")
    _scoped_ids_var.set(_tokens.get(tok))


def assert_device_in_scope(device_id: int | None) -> None:
    if device_id is None:
        return
    sids = get_scoped_device_ids()
    if sids is not None and int(device_id) not in {int(x) for x in sids}:
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Device outside organization scope")
