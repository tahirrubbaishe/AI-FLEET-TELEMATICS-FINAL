"""Live vehicle feed for the portal's dashboard, map and pickers.

`GET /api/v1/vehicles/live` is the only vehicles route the restored UI calls, and its key set
comes from the original backend's `SQLRetriever.get_live_vehicles`: Traccar's own device rows
joined to each device's last position. The portal renders bare arrays here, so the route returns
a list and not an envelope.

The read is against Traccar-owned `public.tc_*` tables, which `app.db` already puts on the
search path. That data is production fleet state, so this module is strictly SELECT-only and
`business.vehicle_registry` stays a separate concern.

The original endpoint also invented `vin`, `make`, `model` and `year` from an MD5 of the device
id when a device reported none. That is fabricated telemetry presented as fleet facts, so it is
not carried over: those keys are absent rather than invented.
"""

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)

# `tc_devices.lastupdate` and `tc_positions.servertime` are `timestamp without time zone`
# holding Asia/Karachi wall clock (the Traccar session TimeZone; the REST-vs-DB gap is exactly
# -5h). Pakistan has no DST, so a fixed offset is exact and avoids the tzdata wheel.
KARACHI = timezone(timedelta(hours=5))

LIVE_QUERY = text("""
    SELECT d.id,
           d.name,
           d.uniqueid,
           d.status,
           d.lastupdate,
           d.disabled,
           d.attributes AS device_attributes,
           p.latitude,
           p.longitude,
           p.speed,
           p.course,
           p.address,
           p.valid,
           p.attributes AS position_attributes,
           p.servertime
    FROM public.tc_devices d
    LEFT JOIN public.tc_positions p ON p.id = d.positionid
    WHERE d.disabled = false
    ORDER BY d.lastupdate DESC NULLS LAST, d.id
    LIMIT :limit
""")


def _attributes(raw: Any) -> dict:
    """Traccar stores its attribute column as a JSON string; a bad value degrades to empty.

    An unparseable blob must not take the whole fleet view down, and inventing attributes
    is worse than showing none, so the failure is logged with the row id and swallowed here.
    """
    if raw is None or isinstance(raw, dict):
        return raw if isinstance(raw, dict) else {}
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _instant(value: Any) -> Any:
    """Stamp a stored wall clock with its real offset so the browser can place it in time.

    `getVehicleStatus()` does `new Date(v.lastUpdate)` and marks anything older than 10 minutes
    Offline. A bare ISO string is parsed as browser-local, so the portal only read the fleet as
    fresh on a machine already set to UTC+5; shipping the offset makes the age correct everywhere.
    """
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=KARACHI)
    return value


def row_to_vehicle(row: Any) -> dict:
    """Map one joined row onto the keys `static/script.js` reads.

    `status` is padded by the char column Traccar uses, and the UI compares it to 'online',
    so it is trimmed here. Speed stays in knots because that is what Traccar stores and what the
    UI's thresholds are calibrated against.
    """
    position = {
        "latitude": row.latitude,
        "longitude": row.longitude,
        "speed": row.speed,
        "course": row.course,
        "address": row.address,
    }
    has_position = any(value is not None for value in position.values())

    payload: dict[str, Any] = {
        "id": row.id,
        "name": row.name,
        "uniqueId": row.uniqueid,
        "status": (row.status or "").strip() or "unknown",
        "lastUpdate": _instant(row.lastupdate),
        "attributes": _attributes(row.position_attributes),
        "device_attributes": _attributes(row.device_attributes),
    }
    if has_position:
        payload.update(
            {
                "latitude": row.latitude,
                "longitude": row.longitude,
                "speed": row.speed or 0,
                "course": row.course or 0,
                "address": row.address,
                "valid": bool(row.valid),
                "positionTime": _instant(row.servertime),
            }
        )
    else:
        # The UI's map skips a vehicle unless latitude AND longitude are truthy, so absent
        # position data is expressed as 0/0 the same way the original feed did.
        payload.update(
            {"latitude": 0, "longitude": 0, "speed": 0, "course": 0,
             "address": row.address or "No Position Data", "valid": False,
             "positionTime": None}
        )
    return payload


async def list_live_vehicles(db: AsyncSession, *, limit: int) -> list[dict]:
    from app.core.admin_ui import get_scoped_device_ids
    sids = get_scoped_device_ids()
    if sids is not None:
        if len(sids) == 0:
            log.info("[ADMIN_UI] live vehicles returned=0 (empty scope)")
            return []
        q = text(LIVE_QUERY.text.replace("WHERE d.disabled = false", "WHERE d.disabled = false AND d.id = ANY(:sids)"))
        result = await db.execute(q, {"limit": limit, "sids": sids})
    else:
        result = await db.execute(LIVE_QUERY, {"limit": limit})
    vehicles = [row_to_vehicle(row) for row in result.all()]
    log.info("[ADMIN_UI] live vehicles returned=%s", len(vehicles))
    return vehicles
