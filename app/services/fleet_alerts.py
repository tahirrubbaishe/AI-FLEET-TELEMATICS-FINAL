"""Alerts for the portal's bell and Alerts page (Phase C12, read state and actions in Phase C13).

The UI calls the list (script.js:9325 for the bell modal and 10037 for the full page, one shape for
both), `/alerts/summary` (9671), `/alerts/unread-count` (9623), `POST /alerts/mark-read` (9458, 9469)
and the per-row actions `PUT /alerts/{id}/acknowledge` (9480), `PUT /alerts/{id}/action` (9489) and
`DELETE /alerts/{id}/dismiss` (9500, 9514). Every key emitted here is read at one of those
sites, and the field names are the original backend's `fleet_alerts` contract (`data_import.py:1933`)
because that is what the portal still renders.

The source is `public.tc_events` (read-only production Traccar storage) joined to `public.tc_devices`
for the vehicle name. Nothing is invented: Traccar here files driving quality as generic `type='alarm'`
rows whose name lives in the `attributes` JSON text, so an alert's type is that alarm value - or the
event type when there is no alarm - lower-cased with an underscore at each camel hump. That lands on
exactly the keys the portal's own filter dropdown offers (`hard_braking`, `overspeed`,
`device_moving`, `geofence_enter`, ...). A type this deployment never records, such as `device_offline`
or `custom_alert`, therefore returns no rows rather than a manufactured one.

Classification runs twice, as twins that must agree: in Python for the few dozen rows a response
carries, and in SQL for the filters and counts, where the rule is inverted (`hard_braking` ->
`"alarm":"hardBraking"`) into `LIKE`/`= ANY` predicates. The inversion is asserted over the whole
vocabulary by the tests. It is not cosmetic - measuring against the live stream, the per-row
`regexp_match`/`regexp_replace` form cost 7.64 s for the 60-day summary window and these predicates
cost 0.59 s for the same rows with the same counts. Rows are therefore fetched in two steps as well:
the ordering pass carries only `id` and `eventtime`, and the attributes are re-read by primary key for
the page. A full scan of this table is 0.3 s; carrying a 4 KB JSON column through a sort of hundreds
of thousands of rows is what made a date-filtered request take 13 s.

Read state lives in `business.alert_read` (Phase C13), the one table this platform owns for it:
`mark-read` inserts the event ids the operator opened, and every unread figure, read filter and
per-row `is_read` flag is an anti-join against it. It therefore survives a restart and it is shared
by every worker, which the process-local dictionary it replaced was neither of. `alert_id` has no
foreign key into `public.tc_events` on purpose - Traccar owns and prunes that table, and a
referential edge from production storage into this schema would make Traccar's own cleanup fail.
Acknowledging and dismissing have no storage of their own: those two routes mark the event read and
no more, so the list keeps reporting `is_acknowledged: false` rather than inventing a state nobody
persisted. `/alerts/{id}/action`, `/alerts/create`, `/alerts/preferences` and
`/alerts/severity-context` are called by the portal and are not served by this backend at all.
"""

import logging
import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# Reused rather than re-declared: the offset rule C11 proved the panel needs (`created_at` goes
# through `new Date(...)`), and the Karachi convention the stored columns follow.
from app.services.analytics_summary import _event_time
from app.services.live_vehicles import KARACHI

log = logging.getLogger(__name__)

UNREAD_WINDOW_HOURS = 24
DEFAULT_LIMIT = 50
MAX_LIMIT = 500
MAX_VEHICLE_FILTER_LENGTH = 100
MAX_MARKED_IDS_PER_CALL = 1000

# The one table this platform owns for the bell. `alert_read` is written here; every unread figure,
# read filter and `is_read` flag is an anti-join against it.
READ_TABLE = "business.alert_read"

# The summary card is labelled "30-day trend" and prints "30d / Prev" under every row, so the whole
# payload is the current 30 days measured against the 30 days before it. The original backend showed
# all-time numbers in that card against 30-day sub-labels, which is the disagreement that made it look
# fabricated; an all-time figure also has no snapshot to come from on a shared 665k-row stream.
TREND_DAYS = 30
DAILY_TREND_DAYS = 14
TOP_VEHICLES_LIMIT = 10
MAX_WINDOW_DAYS = TREND_DAYS * 2

# `attributes` is `character varying`, so the jsonb operators are unavailable and a cast would abort
# the statement on one malformed row; the alarm name is matched out by pattern instead. Bound as a
# parameter like the LIKE patterns in `driver_analytics`, never interpolated into the SQL. Only the
# page rows (at most `MAX_LIMIT`) are read this way; the filters use the inverted predicates below.
ALARM_PATTERN = '"alarm":"([^"]+)"'

# Postgres AREs have no lookbehind, so a hump is a lower-case-or-digit followed by an upper-case
# letter and both are kept. `deviceMoving` -> `device_moving`, `hardBraking` -> `hard_braking`.
_HUMP = re.compile("([a-z0-9])([A-Z])")

# A request can only ask for a type spelled the way the rule above spells its output. Anything else is
# rejected before it reaches the SQL, so no request can put text into a statement.
_KEY_SHAPE = re.compile("^[a-z0-9]{1,32}(_[a-z0-9]{1,32}){0,7}$")

# Some events carry a type whose name is not the alert's name. `deviceOverspeed` is the event and
# `overspeed` is what the portal calls it, and it is also recorded as an alarm of that name here.
TYPE_NAME_OVERRIDES = {"deviceOverspeed": "overspeed"}

# Severity follows the wording the portal prints on its own Severity Breakdown card (script.js:9790):
# critical = "safety critical (accident, fatigue)", warning = "geofence breaches, device issues
# (battery, power off, fault)", info = "routine ignition/movement, maintenance". The safety list is
# the original backend's `accident, fatigue_driving, jamming` (`data_import.py:2605`) plus `sos`,
# which that file already counts among the security events. Anything in neither list is info, which is
# why `general`, `device_moving` and `parking` land there instead of being reassigned.
CRITICAL_TYPES = ["accident", "fatigue_driving", "jamming", "sos"]
WARNING_TYPES = [
    "hard_braking", "hard_acceleration", "hard_cornering", "overspeed", "speed_alert",
    "geofence_enter", "geofence_exit", "device_offline", "device_online", "low_battery",
    "power_off", "power_cut", "fault", "gps_antenna_cut", "tampering", "removing", "tow",
]

HARD_BRAKING = ["hard_braking"]
HARD_ACCELERATION = ["hard_acceleration"]
HARD_CORNERING = ["hard_cornering"]
OVERSPEED = ["overspeed", "speed_alert"]
HARSH_DRIVING = HARD_BRAKING + HARD_ACCELERATION + HARD_CORNERING + OVERSPEED


# ---------------------------------------------------------------- the vocabulary, in Python

def _camel_to_snake(name: str) -> str:
    return _HUMP.sub(r"\1_\2", name).lower()


def _snake_to_camel(key: str) -> str:
    head, *rest = key.split("_")
    return head + "".join(word[:1].upper() + word[1:] for word in rest)


def alert_type_for(event_type: Any, alarm: Any) -> str:
    """The portal key for one event: the SQL rule's Python twin, applied to a page row."""
    if event_type == "alarm":
        source = alarm or "alarm"
    else:
        source = TYPE_NAME_OVERRIDES.get(str(event_type), str(event_type or ""))
    return _camel_to_snake(str(source)) or "alarm"


def severity_for(alert_type: str) -> str:
    if alert_type in CRITICAL_TYPES:
        return "critical"
    if alert_type in WARNING_TYPES:
        return "warning"
    return "info"


# ---------------------------------------------------------------- the vocabulary, in SQL
#
# One predicate per portal key, true for exactly the events `alert_type_for` would give that key. The
# slot names below are always written by this module - a request only ever reaches slot `req` for a
# key that passed `_KEY_SHAPE` - so no request can name a parameter or a column.

_ALARM_KEY_OPEN = '"alarm":"%'


def _key_predicate(key: str, slot: str) -> tuple[str, dict[str, Any]]:
    if key == "alarm":
        # The fallback bucket: an `alarm` event whose attributes carry no alarm name.
        return ("(e.type = 'alarm' AND COALESCE(e.attributes, '') NOT LIKE :alarm_open)",
                {"alarm_open": _ALARM_KEY_OPEN})
    camel = _snake_to_camel(key)
    names = [camel] + [t for t, v in TYPE_NAME_OVERRIDES.items() if v == key]
    return (
        f"((e.type = 'alarm' AND COALESCE(e.attributes, '') LIKE :pat_{slot})"
        f" OR e.type = ANY(:types_{slot}))",
        {f"pat_{slot}": f'%"alarm":"{camel}"%', f"types_{slot}": names},
    )


def _set_predicate(keys: list[str], prefix: str) -> tuple[str, dict[str, Any]]:
    arms: list[str] = []
    params: dict[str, Any] = {}
    for index, key in enumerate(keys):
        sql, slot_params = _key_predicate(key, f"{prefix}{index}")
        arms.append(sql)
        params.update(slot_params)
    return "(" + " OR ".join(arms) + ")", params


CRITICAL_SQL, _CRITICAL_PARAMS = _set_predicate(CRITICAL_TYPES, "crit")
WARNING_SQL, _WARNING_PARAMS = _set_predicate(WARNING_TYPES, "warn")
# `info` is everything the two lists do not claim, so it cannot drift from them.
INFO_SQL = f"NOT {CRITICAL_SQL} AND NOT {WARNING_SQL}"
SEVERITY_SQL = {"critical": CRITICAL_SQL, "warning": WARNING_SQL, "info": INFO_SQL}
# Each severity is passed only the parameters its own predicate binds.
SEVERITY_PARAMS = {"critical": _CRITICAL_PARAMS, "warning": _WARNING_PARAMS,
                   "info": {**_CRITICAL_PARAMS, **_WARNING_PARAMS}}

# The four counts the Behaviour card and the Repeat Offenders card both read, spelled once.
BRAKING_SQL, _BRAKING_P = _key_predicate("hard_braking", "fam_braking")
ACCELERATION_SQL, _ACCELERATION_P = _key_predicate("hard_acceleration", "fam_acceleration")
CORNERING_SQL, _CORNERING_P = _key_predicate("hard_cornering", "fam_cornering")
OVERSPEED_SQL, _OVERSPEED_P = _key_predicate("overspeed", "fam_overspeed")
FAMILY_PARAMS = {**_BRAKING_P, **_ACCELERATION_P, **_CORNERING_P, **_OVERSPEED_P}


def _fill(template: str, **mapping: str) -> Any:
    """Substitute only this module's predicate fragments into a statement and compile it."""
    filled = template
    for token, sql in mapping.items():
        filled = filled.replace("{" + token + "}", sql)
    if "{" in filled or "}" in filled:
        raise ValueError("unfilled placeholder in alert statement")
    return text(filled)


SUMMARY_PARAMS = {**_CRITICAL_PARAMS, **_WARNING_PARAMS, **FAMILY_PARAMS}

# The predicates are materialised as one boolean per family per row, then the counts read the
# booleans. Repeating each predicate inside its own `FILTER` instead costs the same comparison twice
# (current period and previous) and Postgres does not common-subexpression those, which is the
# difference measured above between 0.6 s and several seconds on this window.
SUMMARY_STATEMENT = _fill(
    """
    WITH flags AS (
        SELECT e.eventtime >= :since_current AS current_period,
               {braking} AS k_braking,
               {acceleration} AS k_acceleration,
               {cornering} AS k_cornering,
               {overspeed} AS k_overspeed,
               {critical} AS k_critical,
               {warning} AS k_warning
        FROM public.tc_events e
        WHERE e.eventtime > :since_previous AND e.eventtime < :until
    ),
    scoped AS (
        SELECT flags.*,
               (k_braking OR k_acceleration OR k_cornering OR k_overspeed) AS k_harsh
        FROM flags
    )
    SELECT count(*) FILTER (WHERE current_period) AS total,
           count(*) FILTER (WHERE current_period AND k_braking) AS braking,
           count(*) FILTER (WHERE NOT current_period AND k_braking) AS braking_previous,
           count(*) FILTER (WHERE current_period AND k_acceleration) AS acceleration,
           count(*) FILTER (WHERE NOT current_period AND k_acceleration) AS acceleration_previous,
           count(*) FILTER (WHERE current_period AND k_cornering) AS cornering,
           count(*) FILTER (WHERE NOT current_period AND k_cornering) AS cornering_previous,
           count(*) FILTER (WHERE current_period AND k_overspeed) AS overspeed,
           count(*) FILTER (WHERE NOT current_period AND k_overspeed) AS overspeed_previous,
           count(*) FILTER (WHERE current_period AND k_harsh) AS harsh,
           count(*) FILTER (WHERE NOT current_period AND k_harsh) AS harsh_previous,
           count(*) FILTER (WHERE current_period AND k_critical) AS critical,
           count(*) FILTER (WHERE current_period AND k_warning) AS warning
    FROM scoped
    """,
    braking=BRAKING_SQL, acceleration=ACCELERATION_SQL, cornering=CORNERING_SQL,
    overspeed=OVERSPEED_SQL, critical=CRITICAL_SQL, warning=WARNING_SQL,
)

# The card is "Top Repeat Offenders", so it ranks on the driving-quality events and its `total` is the
# row's own parts (braking + accel + cornering + speeding). The original backend ranked on every alert
# row a vehicle had, which put the busiest vehicle first whether or not it drove badly.
TOP_VEHICLES_STATEMENT = _fill(
    """
    WITH flags AS (
        SELECT d.name AS vehicle,
               {braking} AS k_braking,
               {acceleration} AS k_acceleration,
               {cornering} AS k_cornering,
               {overspeed} AS k_overspeed
        FROM public.tc_events e
        JOIN public.tc_devices d ON d.id = e.deviceid
        WHERE e.eventtime > :since AND e.eventtime < :until
    ),
    scoped AS (
        SELECT flags.*,
               (k_braking OR k_acceleration OR k_cornering OR k_overspeed) AS k_harsh
        FROM flags
    )
    SELECT vehicle,
           count(*) FILTER (WHERE k_harsh) AS total,
           count(*) FILTER (WHERE k_braking) AS braking,
           count(*) FILTER (WHERE k_acceleration) AS accel,
           count(*) FILTER (WHERE k_cornering) AS cornering,
           count(*) FILTER (WHERE k_overspeed) AS speeding
    FROM scoped
    WHERE vehicle IS NOT NULL
    GROUP BY vehicle
    HAVING count(*) FILTER (WHERE k_harsh) > 0
    ORDER BY count(*) FILTER (WHERE k_harsh) DESC, vehicle
    LIMIT :limit
    """,
    braking=BRAKING_SQL, acceleration=ACCELERATION_SQL, cornering=CORNERING_SQL,
    overspeed=OVERSPEED_SQL,
)

DAILY_TREND_SQL = text("""
    SELECT to_char(date_trunc('day', eventtime), 'YYYY-MM-DD') AS day, count(*) AS events
    FROM public.tc_events
    WHERE eventtime > :since AND eventtime < :until
    GROUP BY 1
    ORDER BY 1
""")

# The C13 brief asks the summary for "a count of events by type over the last 24h". This is the same
# extraction the page rows use, so `alert_type_for` can classify the groups with the one rule the list
# already follows - only a dozen-odd groups come back, and the regexp runs on the window's rows rather
# than the table's 665k. Measured against the live stream: 0.15 s for the whole statement.
BY_TYPE_SQL = text("""
    SELECT e.type AS event_type,
           (regexp_match(COALESCE(e.attributes, ''), :alarm_pattern))[1] AS alarm,
           count(*) AS events
    FROM public.tc_events e
    WHERE e.eventtime > :since AND e.eventtime < :until
    GROUP BY 1, 2
""")

# The bell's number needs neither the device join nor the vocabulary: it is the brief's
# `eventtime > now() - 24 hours` minus the ids recorded in `business.alert_read`. `tc_events` has no
# index on `eventtime` alone (only `(deviceid, eventtime)`), so this stays a bounded scan; the read
# side of the join is an index probe into a table that holds at most the marks one operator makes.
READ_JOIN = f"LEFT JOIN {READ_TABLE} ar ON ar.alert_id = e.id"
UNREAD_SQL = text(f"""
    SELECT count(*) AS window_total,
           count(*) FILTER (WHERE ar.alert_id IS NULL) AS unread
    FROM public.tc_events e
    {READ_JOIN}
    WHERE e.eventtime > :since AND e.eventtime < :until
""")

# The ordering pass carries two narrow columns; the JSON text is re-read by primary key for the page.
# The read-state join is only injected when a request filters on it, because the default listing must
# not pay for an anti-join it does not use - `{joins}` is empty otherwise.
PAGE_SQL_TEMPLATE = """
    WITH page AS (
        SELECT e.id, e.eventtime, count(*) OVER () AS total
        FROM public.tc_events e
        JOIN public.tc_devices d ON d.id = e.deviceid
{joins}
        WHERE e.eventtime > :since AND e.eventtime < :until
          AND (:vehicle = '' OR d.name ILIKE '%' || :vehicle || '%')
{clauses}
        ORDER BY e.eventtime DESC, e.id DESC
        LIMIT :limit OFFSET :offset
    )
    SELECT p.total, e.id, e.eventtime, e.type AS event_type,
           (regexp_match(e.attributes, :alarm_pattern))[1] AS alarm,
           e.geofenceid, d.name AS vehicle, ar.alert_id IS NOT NULL AS is_read
    FROM page p
    JOIN public.tc_events e ON e.id = p.id
    JOIN public.tc_devices d ON d.id = e.deviceid
    """ + READ_JOIN + """
    ORDER BY p.eventtime DESC, p.id DESC
"""

COUNT_SQL_TEMPLATE = """
    SELECT count(*) AS total
    FROM public.tc_events e
    JOIN public.tc_devices d ON d.id = e.deviceid
{joins}
    WHERE e.eventtime > :since AND e.eventtime < :until
      AND (:vehicle = '' OR d.name ILIKE '%' || :vehicle || '%')
{clauses}
"""

# The dropdown's two read states, as the anti-join arms.
READ_ARMS = {"0": "ar.alert_id IS NULL", "1": "ar.alert_id IS NOT NULL"}


def _scoping_clauses(alert_type: str, severity: str,
                     read_filter: str) -> tuple[str, str, dict[str, Any]]:
    """The request's filters as SQL arms, the join they need, and the parameters they bind.

    Each filter is one `AND <predicate>` on a constant-shaped predicate, so an absent filter costs
    nothing at all rather than costing a comparison per row.
    """
    clauses: list[str] = []
    joins = ""
    params: dict[str, Any] = {}
    if alert_type:
        sql, key_params = _key_predicate(alert_type, "req")
        clauses.append(f"          AND {sql}")
        params.update(key_params)
    if severity in SEVERITY_SQL:
        clauses.append(f"          AND {SEVERITY_SQL[severity]}")
        params.update(SEVERITY_PARAMS[severity])
    if read_filter in READ_ARMS:
        clauses.append(f"          AND {READ_ARMS[read_filter]}")
        joins = f"        {READ_JOIN}"
    return ("\n".join(clauses) if clauses else "          AND TRUE"), joins, params


# ---------------------------------------------------------------- read state (persistent)

EVENT_EXISTS_SQL = text("SELECT 1 FROM public.tc_events WHERE id = :id")
EXISTING_EVENT_IDS_SQL = text("SELECT id FROM public.tc_events WHERE id = ANY(:ids)")

# The brief's `ON CONFLICT DO NOTHING`: re-opening a row the operator already saw cannot fail and
# cannot grow the table. `RETURNING` is what tells a newly-marked row from an already-read one.
MARK_READ_SQL = text(f"""
    INSERT INTO {READ_TABLE} (alert_id)
    SELECT unnest(CAST(:ids AS bigint[]))
    ON CONFLICT (alert_id) DO NOTHING
    RETURNING alert_id
""")

# "Mark all read" is the bell's window, not the whole stream: it marks the events the operator can
# actually be shown, which at the 24-hour default is a few thousand rows. The anti-join keeps the
# write to the ones that are genuinely unread, so a second click writes nothing.
MARK_WINDOW_SQL = text(f"""
    INSERT INTO {READ_TABLE} (alert_id)
    SELECT e.id
    FROM public.tc_events e
    {READ_JOIN}
    WHERE e.eventtime > :since AND e.eventtime < :until AND ar.alert_id IS NULL
    ON CONFLICT (alert_id) DO NOTHING
    RETURNING alert_id
""")


async def mark_read_event_ids(db: AsyncSession, ids: list[int]) -> tuple[int, int]:
    """Record the events the operator opened, ignoring ids this stream does not hold.

    The existence check is a bounded primary-key lookup, and it is what keeps a caller's junk from
    landing in a table every later bell poll has to anti-join against.
    """
    requested = sorted({int(value) for value in ids})
    found = {row.id for row in (await db.execute(
        EXISTING_EVENT_IDS_SQL, {"ids": requested}
    )).all()}
    if not found:
        return 0, len(requested)
    marked = (await db.execute(MARK_READ_SQL, {"ids": sorted(found)})).all()
    await db.commit()
    return len(marked), len(requested) - len(found)


async def mark_all_read(db: AsyncSession) -> int:
    """Mark the bell's window read, returning how many rows that newly wrote."""
    until = _now()
    from app.core.admin_ui import get_scoped_device_ids
    _sids = get_scoped_device_ids()
    if _sids is not None and not _sids:
        return 0
    _mq = MARK_WINDOW_SQL if _sids is None else text(MARK_WINDOW_SQL.text.replace("ar.alert_id IS NULL", "ar.alert_id IS NULL AND e.deviceid = ANY(:sids)", 1))
    _mp = {"since": until - timedelta(hours=UNREAD_WINDOW_HOURS), "until": until}
    if _sids is not None:
        _mp["sids"] = list(_sids)
    marked = (await db.execute(_mq, _mp)).all()
    await db.commit()
    return len(marked)


async def mark_event_read(db: AsyncSession, event_id: int) -> bool:
    """Mark one event seen; False when the stream holds no such event.

    Acknowledge and dismiss have no storage of their own (the module docstring says why), so this is
    the one durable effect those two routes have.
    """
    exists = (await db.execute(EVENT_EXISTS_SQL, {"id": event_id})).scalar_one_or_none() is not None
    if exists:
        await mark_read_event_ids(db, [event_id])
    return exists


# ---------------------------------------------------------------- labels, stamps, windows


def _now() -> datetime:
    """The naive Asia/Karachi wall clock `eventtime` holds."""
    return datetime.now(KARACHI).replace(tzinfo=None)


def _stamp(value: Any) -> Any:
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.replace(tzinfo=KARACHI)
    return value.isoformat() if isinstance(value, datetime) else value


def _local_text(value: Any) -> str:
    stamp = _event_time(value)
    return stamp.strftime("%Y-%m-%d %H:%M:%S") if isinstance(stamp, datetime) else ""


# The portal's own label dictionary (script.js:10107), so the title column and the type chip in one
# row cannot disagree. Anything absent falls back to the derived key, which is Traccar's own alarm
# name rather than a label invented here.
TYPE_LABELS = {
    "hard_acceleration": "Hard Acceleration", "hard_braking": "Hard Braking",
    "hard_cornering": "Hard Cornering", "overspeed": "Overspeed", "speed_alert": "Speed Alert",
    "device_moving": "Moving", "device_stopped": "Stopped", "device_online": "Online",
    "device_offline": "Offline", "ignition_on": "Ignition On", "ignition_off": "Ignition Off",
    "driver_changed": "Driver Changed", "jamming": "GPS Jamming", "fatigue_driving": "Fatigue Driving",
    "accident": "Accident", "low_battery": "Low Battery", "power_off": "Power Off",
    "power_cut": "Power Cut", "fault": "Device Fault", "excessive_idle": "Excessive Idle",
    "idle_alert": "Idle Alert", "maintenance": "Maintenance", "imei_missing": "IMEI Missing",
    "geofence_enter": "Geofence Enter", "geofence_exit": "Geofence Exit",
    "custom_alert": "Custom Alert", "sos": "SOS", "tampering": "Tampering",
    "tow": "Tow", "removing": "Device Removed", "gps_antenna_cut": "GPS Antenna Cut",
    "alarm": "Alarm",
}


def _label(alert_type: str) -> str:
    return TYPE_LABELS.get(alert_type) or alert_type.replace("_", " ").title()


def _parse_date(value: str, parameter: str, *, end_of_day: bool) -> datetime:
    """A `YYYY-MM-DD` filter as the naive Karachi boundary the stored columns use."""
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"{parameter} must be YYYY-MM-DD") from exc
    return parsed + timedelta(days=1) if end_of_day else parsed


def _window(date_from: str | None, date_to: str | None) -> tuple[datetime, datetime]:
    """The event window to read: the 24-hour bell window unless the operator picked dates.

    The floor is bounded so one click on an old date cannot become an unbounded scan of a shared
    production table; `MAX_WINDOW_DAYS` is the 60 days the summary card already covers.
    """
    until = _now()
    since = until - timedelta(hours=UNREAD_WINDOW_HOURS)
    floor = until - timedelta(days=MAX_WINDOW_DAYS)
    if date_from:
        since = max(_parse_date(date_from, "date_from", end_of_day=False), floor)
    if date_to:
        until = min(_parse_date(date_to, "date_to", end_of_day=True), until)
    if until <= since:
        raise ValueError("date_to must be after date_from")
    return since, until


def _read_filter(value: str) -> str:
    """The dropdown sends `0` = unread only, `1` = read only, `''` = no filter."""
    return {"0": "0", "false": "0", "1": "1", "true": "1"}.get(value, "")


def normalise_alert_type(value: str) -> str:
    """A type filter as the portal spells it, or `''` when it is not a key the rule can name."""
    candidate = (value or "").strip().lower()
    return candidate if _KEY_SHAPE.match(candidate) else ""


def _count(value: Any) -> int:
    return int(value or 0)


def by_type_counts(rows: Any) -> dict[str, int]:
    """The summary's "count of events by type", from `(event_type, alarm, events)` groups.

    Classified with `alert_type_for`, the same rule a page row follows, and summed per key - two
    different events can name one portal type, since overspeed arrives both as an `overspeed` alarm
    and as a `deviceOverspeed` event. Largest first, ties by name, so the payload reads as a ranking.
    """
    counts: dict[str, int] = {}
    for row in rows:
        key = alert_type_for(row.event_type, row.alarm)
        counts[key] = counts.get(key, 0) + _count(row.events)
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _trend(current: int, previous: int) -> dict:
    """`this_week`/`last_week`/`change_pct` are the keys the card reads; each window is 30 days, which
    is what the card prints beside them. The names are inherited, not a claim about weeks."""
    pct = round((current - previous) / previous * 100, 1) if previous > 0 else (
        100 if current > 0 else 0
    )
    return {"this_week": current, "last_week": previous, "change_pct": pct}


# ---------------------------------------------------------------- response shapes


def alert_row_to_payload(row: Any) -> dict:
    """One `tc_events` row in the `fleet_alerts` shape the portal renders.

    `is_read` comes from the page query's anti-join against `business.alert_read`, so it is the same
    fact the bell counts and it survives a restart.

    `is_acknowledged`, `acknowledged_by`, `acknowledged_at` and `action_taken` have no storage on this
    platform - acknowledge and dismiss only record that the event was seen, and `/action` is not served
    at all - so they carry the same empty values the original backend returned on its Traccar fallback
    path (`data_import.py:2043`) rather than a fabricated state.
    """
    alert_type = alert_type_for(row.event_type, row.alarm)
    details: dict[str, Any] = {"event_type": row.event_type}
    if row.alarm:
        details["alarm"] = row.alarm
    if row.geofenceid:
        details["geofence_id"] = row.geofenceid
    return {
        "id": row.id,
        "vehicle": row.vehicle,
        "alert_type": alert_type,
        "severity": severity_for(alert_type),
        "title": _label(alert_type),
        "message": (
            f"Traccar {row.event_type}"
            + (f" / {row.alarm}" if row.alarm else "")
            + f" recorded at {_local_text(row.eventtime)}"
        ),
        "details": details,
        "is_read": bool(row.is_read),
        "created_at": _stamp(row.eventtime),
        "is_acknowledged": False,
        "acknowledged_by": None,
        "acknowledged_at": None,
        "action_taken": None,
    }


# ---------------------------------------------------------------- routes


async def unread_count(db: AsyncSession) -> int:
    """Events in the bell window that `business.alert_read` does not hold yet."""
    until = _now()
    from app.core.admin_ui import get_scoped_device_ids
    _sids = get_scoped_device_ids()
    if _sids is not None and not _sids:
        return 0
    _uq = UNREAD_SQL if _sids is None else text(UNREAD_SQL.text + " AND e.deviceid = ANY(:sids)")
    _up = {"since": until - timedelta(hours=UNREAD_WINDOW_HOURS), "until": until}
    if _sids is not None:
        _up["sids"] = list(_sids)
    row = (await db.execute(_uq, _up)).one()
    return _count(row.unread)


async def list_alerts(
    db: AsyncSession,
    *,
    alert_type: str = "",
    severity: str = "",
    vehicle: str = "",
    is_read: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
) -> dict:
    """The Alerts page and the bell modal. `unread` is the bell number, not a count of this page."""
    since, until = _window(date_from, date_to)
    clauses, joins, filter_params = _scoping_clauses(
        normalise_alert_type(alert_type), severity, _read_filter(is_read)
    )
    from app.core.admin_ui import get_scoped_device_ids
    _sids = get_scoped_device_ids()
    if _sids is not None and not _sids:
        return {"alerts": [], "total": 0, "unread": 0, "limit": limit, "offset": offset}
    params = dict(filter_params)
    if _sids is not None:
        clauses = list(clauses) + ["e.deviceid = ANY(:sids)"]
        params["sids"] = list(_sids)
    params.update({
        "since": since,
        "until": until,
        "vehicle": vehicle[:MAX_VEHICLE_FILTER_LENGTH].strip(),
        "limit": limit,
        "offset": offset,
        "alarm_pattern": ALARM_PATTERN,
    })
    rows = list((await db.execute(
        _fill(PAGE_SQL_TEMPLATE, clauses=clauses, joins=joins), params
    )).all())

    if rows:
        total = _count(rows[0].total)
    else:
        # `count(*) OVER ()` vanishes with the rows it counted, so an offset past the end needs this.
        count_params = {k: v for k, v in params.items() if k not in ("limit", "offset", "alarm_pattern")}
        total = _count((await db.execute(
            _fill(COUNT_SQL_TEMPLATE, clauses=clauses, joins=joins), count_params
        )).one().total)

    unread = await unread_count(db)
    log.info(
        "[ADMIN_UI] alerts since=%s returned=%s total=%s unread=%s",
        params["since"], len(rows), total, unread,
    )
    return {
        "alerts": [alert_row_to_payload(row) for row in rows],
        "total": total,
        "unread": unread,
        "limit": limit,
        "offset": offset,
    }


async def get_summary(db: AsyncSession) -> dict:
    """The Alerts dashboard: eco counts against the previous window, severity, offenders, trend."""
    until = _now()
    since_current = until - timedelta(days=TREND_DAYS)

    summary_params = SUMMARY_PARAMS | {
        "since_current": since_current,
        "since_previous": until - timedelta(days=TREND_DAYS * 2),
        "until": until,
    }
    from app.core.admin_ui import get_scoped_device_ids
    _sids = get_scoped_device_ids()
    _sc = lambda st: st if _sids is None else text(st.text.replace("< :until", "< :until AND e.deviceid = ANY(:sids)", 1))
    _sp = lambda d: d if _sids is None else (d | {"sids": list(_sids)})
    aggregate = (await db.execute(_sc(SUMMARY_STATEMENT), _sp(summary_params))).one()

    top_params = FAMILY_PARAMS | {"since": since_current, "until": until,
                                  "limit": TOP_VEHICLES_LIMIT}
    top_rows = (await db.execute(_sc(TOP_VEHICLES_STATEMENT), _sp(top_params))).all()

    daily_rows = (await db.execute(_sc(DAILY_TREND_SQL), _sp({
        "since": until - timedelta(days=DAILY_TREND_DAYS), "until": until,
    }))).all()

    by_type_rows = (await db.execute(_sc(BY_TYPE_SQL), _sp({
        "since": until - timedelta(hours=UNREAD_WINDOW_HOURS), "until": until,
        "alarm_pattern": ALARM_PATTERN,
    }))).all()
    by_type = by_type_counts(by_type_rows)

    behavior = {
        "hard_braking": _count(aggregate.braking),
        "hard_acceleration": _count(aggregate.acceleration),
        "hard_cornering": _count(aggregate.cornering),
        # This deployment files no idle events. `deviceStopped` means the vehicle stopped, not that it
        # idled, so borrowing it would print a number that does not mean "Excessive Idle".
        "idle": 0,
        "overspeed": _count(aggregate.overspeed),
        "harsh_driving": _count(aggregate.harsh),
    }
    behavior_trend = {
        "hard_braking": _trend(behavior["hard_braking"], _count(aggregate.braking_previous)),
        "hard_acceleration": _trend(behavior["hard_acceleration"], _count(aggregate.acceleration_previous)),
        "hard_cornering": _trend(behavior["hard_cornering"], _count(aggregate.cornering_previous)),
        "idle": _trend(0, 0),
        "overspeed": _trend(behavior["overspeed"], _count(aggregate.overspeed_previous)),
        "harsh_driving": _trend(behavior["harsh_driving"], _count(aggregate.harsh_previous)),
    }
    total = _count(aggregate.total)

    return {
        "total": total,
        "unread": await unread_count(db),
        # No acknowledge storage exists on this platform, so the card's Acknowledged figure is a real
        # zero rather than an estimate of one.
        "acknowledged": 0,
        # The brief's by-type count, and the window it is counted over: everything else in this
        # payload is the 30-day trend, so the difference has to be spelled out rather than guessed.
        "by_type": by_type,
        "by_type_hours": UNREAD_WINDOW_HOURS,
        "behavior": behavior,
        "behavior_trend": behavior_trend,
        "severity": {
            "critical": _count(aggregate.critical),
            "warning": _count(aggregate.warning),
            "info": total - _count(aggregate.critical) - _count(aggregate.warning),
        },
        "top_vehicles": [
            {
                "vehicle": row.vehicle,
                "total": _count(row.total),
                "braking": _count(row.braking),
                "accel": _count(row.accel),
                "cornering": _count(row.cornering),
                "speeding": _count(row.speeding),
                "idle": 0,
            }
            for row in top_rows
        ],
        "daily_trend": [{"date": row.day, "count": _count(row.events)} for row in daily_rows],
        "window_days": TREND_DAYS,
    }
