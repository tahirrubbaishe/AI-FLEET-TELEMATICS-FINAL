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

from fastapi import Header, HTTPException

from app.core.config import settings

log = logging.getLogger(__name__)

MAX_SESSIONS = 64
_tokens: OrderedDict[str, None] = OrderedDict()


def is_configured() -> bool:
    return bool(settings.admin_ui_email and settings.admin_ui_password)


def authenticate(email: str, password: str) -> str:
    """Return a fresh session token, or raise 401/503. Never logs credential material."""
    if not is_configured():
        log.error("ADMIN_UI_EMAIL/ADMIN_UI_PASSWORD are not configured; portal login is disabled")
        raise HTTPException(status_code=503, detail="Admin portal login is not configured")

    email_ok = hmac.compare_digest(
        email.strip().lower(), settings.admin_ui_email.strip().lower()
    )
    password_ok = hmac.compare_digest(password, settings.admin_ui_password)
    if not (email_ok and password_ok):
        # One response for both failure kinds so the endpoint cannot confirm which half was right.
        log.warning("[ADMIN_UI] login rejected")
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = secrets.token_urlsafe(32)
    _tokens[token] = None
    while len(_tokens) > MAX_SESSIONS:
        _tokens.popitem(last=False)
    log.info("[ADMIN_UI] login ok session_count=%s", len(_tokens))
    return token


def portal_name() -> str:
    return settings.admin_ui_name or "Administrator"


async def require_portal_session(authorization: str | None = Header(default=None)) -> None:
    if not is_configured():
        raise HTTPException(status_code=503, detail="Admin portal login is not configured")

    scheme, _, value = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not value.strip() or value.strip() not in _tokens:
        raise HTTPException(status_code=401, detail="Invalid admin session")
