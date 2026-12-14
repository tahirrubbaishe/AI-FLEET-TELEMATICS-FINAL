"""JWT issue/verify helpers and the `get_current_driver` FastAPI dependency (Phase C3).

Tokens are HS256, carry the driver id as `sub`, and expire after `JWT_EXPIRE_DAYS` (7 by
default). Both the login endpoint and this dependency fail closed when `JWT_SECRET_KEY` is
unset, so an unconfigured deployment cannot mint or accept tokens.
"""

import logging
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db import get_db
from app.models.business import Driver

log = logging.getLogger(__name__)

_ALGORITHM = "HS256"


def _secret() -> str:
    if not settings.jwt_secret_key:
        log.error("JWT_SECRET_KEY is not configured; refusing to issue or accept a token")
        raise HTTPException(
            status_code=503, detail="Authentication is not configured on this server"
        )
    return settings.jwt_secret_key


def create_access_token(driver_id: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(driver_id),
        "iat": now,
        "exp": now + timedelta(days=settings.jwt_expire_days),
        "typ": "driver",
    }
    return jwt.encode(payload, _secret(), algorithm=_ALGORITHM)


def decode_access_token(token: str) -> int:
    try:
        payload = jwt.decode(
            token, _secret(), algorithms=[_ALGORITHM], options={"require": ["exp", "sub"]}
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired") from None
    except jwt.InvalidTokenError:
        # One message for every rejection reason: signature, audience, bad shape and
        # malformed tokens must not be distinguishable to the caller.
        raise HTTPException(status_code=401, detail="Invalid token") from None

    try:
        return int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid token") from None


async def get_current_driver(
    request: Request, db: AsyncSession = Depends(get_db)
) -> Driver:
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Authentication required")

    driver_id = decode_access_token(token.strip())
    driver = (await db.execute(select(Driver).where(Driver.id == driver_id))).scalar_one_or_none()
    if driver is None:
        # The token is well-formed but the account is gone (e.g. test data cleaned up).
        raise HTTPException(status_code=401, detail="Driver no longer exists")
    if driver.device_uniqueid is None:
        raise HTTPException(status_code=409, detail="Driver has no device identity")
    return driver

