"""Mobile-debug fix: GET /api/v1/driver/shift/current. No database, no network — the session is
an AsyncMock, so these assert the contract and that the identity comes from the token.
"""

import asyncio
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

from app.api.driver import get_current_shift
from app.models.business import Driver


def _driver(**overrides):
    values = {
        "id": 9,
        "email": "shift-current-test@example.com",
        "password_hash": "x",
        "name": "Test Driver",
        "phone": None,
        "device_uniqueid": "900000000000009",
        "status": "active",
    }
    values.update(overrides)
    return Driver(**values)


def _db_returning(shift):
    scalars = MagicMock()
    scalars.first.return_value = shift
    result = MagicMock()
    result.scalars.return_value = scalars
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    return db


def _normalized_sql(db):
    return " ".join(
        str(db.execute.await_args.args[0].compile(compile_kwargs={"literal_binds": True})).split()
    )


def test_reports_the_open_shift_the_server_owns():
    started = datetime(2026, 10, 27, 6, 55, 18, tzinfo=timezone.utc)
    shift = MagicMock()
    shift.id = 8
    shift.started_at = started

    current = asyncio.run(get_current_shift(_driver(), _db_returning(shift)))

    assert current.active is True
    assert current.shift_id == 8
    assert current.started_at == started


def test_reports_no_shift_without_inventing_one():
    current = asyncio.run(get_current_shift(_driver(), _db_returning(None)))

    assert current.active is False
    assert current.shift_id is None
    assert current.started_at is None


def test_lookup_is_scoped_to_the_token_driver_and_active_status():
    db = _db_returning(None)

    asyncio.run(get_current_shift(_driver(id=42), db))

    rendered = _normalized_sql(db)
    assert "business.shift" in rendered
    assert "status = 'active'" in rendered
    assert "42" in rendered, "the driver id must come from the token, not the request"


def test_response_never_leaks_the_shift_token():
    from app.schemas.driver import ShiftCurrentResponse

    assert "shift_token" not in ShiftCurrentResponse.model_fields
