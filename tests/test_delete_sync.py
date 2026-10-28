"""Unit tests for the admin driver delete and the hourly Traccar reconciliation sweep.

Every external boundary is mocked: no database connection and no Traccar call, so this file
touches neither planner.db nor PC12.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.models.business import Driver
from app.services.delete_sync import delete_driver, sync_deleted_traccar_users
from app.services.traccar_client import TraccarError


def _db_for_driver(driver):
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=driver)
    db.execute = AsyncMock(return_value=result)
    return db


def _db_for_rows(rows):
    db = AsyncMock()
    select_result = MagicMock()
    select_result.all = MagicMock(return_value=rows)
    update_result = MagicMock()
    db.execute = AsyncMock(side_effect=[select_result, update_result])
    return db


def _traccar():
    traccar = AsyncMock()
    traccar.delete_user = AsyncMock(return_value={"id": 2575})
    traccar.delete_device = AsyncMock(return_value={"id": 9223})
    traccar.get_user = AsyncMock(return_value={"id": 2575, "name": "x"})
    return traccar


def test_delete_driver_removes_the_device_then_the_account_then_marks_the_row():
    driver = Driver(id=1, traccar_user_id=2575, traccar_device_id=9223, status="active")
    db, traccar = _db_for_driver(driver), _traccar()
    calls: list[tuple[str, int]] = []
    traccar.delete_device = AsyncMock(side_effect=lambda d: calls.append(("device", d)))
    traccar.delete_user = AsyncMock(side_effect=lambda u: calls.append(("user", u)))

    result = asyncio.run(delete_driver(1, db, traccar))

    assert result == {"status": "deleted", "driver_id": 1}
    assert calls == [("device", 9223), ("user", 2575)], "the account goes last"
    assert driver.status == "deleted"
    db.commit.assert_awaited_once()


def test_delete_driver_treats_already_gone_traccar_rows_as_success():
    driver = Driver(id=2, traccar_user_id=2576, traccar_device_id=9224, status="active")
    db, traccar = _db_for_driver(driver), _traccar()
    # Both are the 404-tolerant client path: already deleted is the outcome the caller wanted.
    traccar.delete_user = AsyncMock(return_value=None)
    traccar.delete_device = AsyncMock(return_value=None)

    asyncio.run(delete_driver(2, db, traccar))

    assert driver.status == "deleted"
    db.commit.assert_awaited_once()


def test_delete_driver_aborts_and_leaves_the_row_when_the_device_delete_fails():
    driver = Driver(id=5, traccar_user_id=2582, traccar_device_id=9230, status="active")
    db, traccar = _db_for_driver(driver), _traccar()
    traccar.delete_device = AsyncMock(
        side_effect=TraccarError("DELETE /api/devices/9230 -> status 500")
    )

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(delete_driver(5, db, traccar))

    assert excinfo.value.status_code == 502
    assert driver.status == "active"
    traccar.delete_user.assert_not_awaited()  # the account is not touched when the device failed
    db.commit.assert_not_awaited()


def test_delete_driver_never_marks_the_row_when_traccar_refuses():
    driver = Driver(id=3, traccar_user_id=2581, status="active")
    db, traccar = _db_for_driver(driver), _traccar()
    traccar.delete_user = AsyncMock(side_effect=TraccarError("DELETE /api/users/2581 -> status 500"))

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(delete_driver(3, db, traccar))

    assert excinfo.value.status_code == 502
    assert driver.status == "active", "a live account must not be orphaned by a silent local delete"
    db.commit.assert_not_awaited()


def test_delete_driver_without_any_traccar_identity_only_marks_the_row():
    driver = Driver(id=4, traccar_user_id=None, traccar_device_id=None, status="pending")
    db, traccar = _db_for_driver(driver), _traccar()

    asyncio.run(delete_driver(4, db, traccar))

    traccar.delete_user.assert_not_awaited()
    traccar.delete_device.assert_not_awaited()
    assert driver.status == "deleted"


def test_delete_driver_unknown_id_is_404():
    db, traccar = _db_for_driver(None), _traccar()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(delete_driver(999, db, traccar))

    assert excinfo.value.status_code == 404
    traccar.delete_user.assert_not_awaited()
    traccar.delete_device.assert_not_awaited()


def test_sync_marks_only_the_drivers_whose_account_returns_404():
    db = _db_for_rows([(1, 10, 100), (2, 20, 200), (3, 30, 300)])
    traccar = _traccar()
    traccar.get_user = AsyncMock(side_effect=[None, {"id": 20}, {"id": 30}])

    marked = asyncio.run(sync_deleted_traccar_users(db, traccar))

    assert marked == 1
    traccar.delete_device.assert_awaited_once_with(100), "only the vanished account's device goes"
    assert db.execute.await_count == 2, "one select then one bulk update"
    db.commit.assert_awaited_once()


def test_sync_removes_nothing_while_every_account_is_present():
    db = _db_for_rows([(1, 10, 100)])
    traccar = _traccar()

    assert asyncio.run(sync_deleted_traccar_users(db, traccar)) == 0
    traccar.delete_device.assert_not_awaited()
    assert db.execute.await_count == 1
    db.commit.assert_not_awaited()


def test_sync_marks_the_row_even_when_its_device_delete_fails():
    db = _db_for_rows([(1, 10, 100)])
    traccar = _traccar()
    traccar.get_user = AsyncMock(return_value=None)
    traccar.delete_device = AsyncMock(side_effect=TraccarError("DELETE /api/devices/100 -> 500"))

    assert asyncio.run(sync_deleted_traccar_users(db, traccar)) == 1, (
        "the account really is gone, so a leftover device row does not keep the driver active"
    )
    db.commit.assert_awaited_once()


def test_sync_skips_the_device_call_when_the_driver_never_had_one():
    db = _db_for_rows([(1, 10, None)])
    traccar = _traccar()
    traccar.get_user = AsyncMock(return_value=None)

    assert asyncio.run(sync_deleted_traccar_users(db, traccar)) == 1
    traccar.delete_device.assert_not_awaited()


def test_sync_leaves_rows_untouched_on_a_traccar_error():
    db = _db_for_rows([(1, 10, 100), (2, 20, 200)])
    traccar = _traccar()
    traccar.get_user = AsyncMock(side_effect=[TraccarError("GET /api/users/10 -> status 500"), None])

    marked = asyncio.run(sync_deleted_traccar_users(db, traccar))

    assert marked == 1, "the failing lookup is skipped, not treated as deleted"
    traccar.delete_device.assert_awaited_once_with(200)
    update_stmt = db.execute.await_args_list[1].args[0]
    rendered = str(update_stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "status='deleted'" in rendered.replace(" ", " ")
    assert "IN (2)" in rendered, "only the driver that really 404s is updated"
