"""Phase C4 unit tests for GET /api/v1/driver/profile. No database, no network: the session
is an AsyncMock, so these assert the contract and the SQL filters only.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

from app.api.driver import get_profile
from app.models.business import Driver


def _driver(**overrides):
    values = {
        "id": 7,
        "email": "profile-test@example.com",
        "password_hash": "x",
        "name": "Test Driver",
        "phone": "+923001234567",
        "device_uniqueid": "777770000000003",
        "status": "active",
    }
    values.update(overrides)
    return Driver(**values)


def _db_returning(registration):
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = registration
    db.execute = AsyncMock(return_value=result)
    return db


def _normalized_sql(db):
    return " ".join(str(db.execute.await_args.args[0].compile(
        compile_kwargs={"literal_binds": True})).split())


def test_profile_returns_the_token_drivers_own_fields_and_active_vehicle():
    driver = _driver()
    db = _db_returning("ABC-1234")

    profile = asyncio.run(get_profile(driver, db))

    assert profile.driver_id == 7
    assert profile.name == "Test Driver"
    assert profile.email == "profile-test@example.com"
    assert profile.phone == "+923001234567"
    assert profile.device_uniqueid == "777770000000003"
    assert profile.status == "active"
    assert profile.active_vehicle == "ABC-1234"


def test_profile_reports_no_vehicle_when_the_lookup_finds_none():
    profile = asyncio.run(get_profile(_driver(phone=None), _db_returning(None)))

    assert profile.active_vehicle is None
    assert profile.phone is None


def test_profile_query_filters_on_the_active_assignment_for_this_driver_only():
    db = _db_returning("ABC-1234")

    asyncio.run(get_profile(_driver(id=42), db))

    rendered = _normalized_sql(db)
    assert "status = 'active'" in rendered
    assert "business.driver_vehicle_assignment" in rendered
    assert "business.vehicle_registry" in rendered
    assert "42" in rendered, "the driver id must come from the token, not the request"


def test_profile_never_returns_the_password_hash():
    from app.schemas.driver import DriverProfileResponse

    assert "password_hash" not in DriverProfileResponse.model_fields
    assert "traccar_user_id" not in DriverProfileResponse.model_fields
