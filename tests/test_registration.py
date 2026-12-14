"""Rollback behaviour of the registration saga, with every external boundary mocked.

No real database connection and no real Traccar call happens here: both are AsyncMock
objects, so this file is safe to run from any cwd and cannot touch planner.db or PC12.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.schemas.auth import DriverRegisterRequest
from app.services.registration import (
    SOURCE_GENERATED,
    SOURCE_HARDWARE_IMEI,
    resolve_uniqueid,
    register_driver,
    valid_imei,
)
from app.services.traccar_client import TraccarError


def _db():
    db = AsyncMock()
    db.add = MagicMock()
    db.scalar = AsyncMock(return_value=None)
    return db


def _traccar():
    traccar = AsyncMock()
    traccar.find_user_by_email = AsyncMock(return_value=None)
    traccar.find_device_by_unique_id = AsyncMock(return_value=None)
    traccar.create_user = AsyncMock(return_value={"id": 501})
    traccar.create_traccar_device = AsyncMock(return_value={"id": 702})
    traccar.link_permission = AsyncMock(return_value=None)
    traccar.delete_user = AsyncMock(return_value=None)
    traccar.delete_device = AsyncMock(return_value=None)
    return traccar


def _payload(imei="888880000000001"):
    return DriverRegisterRequest(
        name="Rollback Test",
        email="rollback-test@example.com",
        password="TestDriver2026!",
        imei=imei,
    )


def test_valid_imei_accepts_only_15_digits():
    assert valid_imei("888880000000001") is True
    assert valid_imei("88888000000000") is False
    assert valid_imei("88888000000000A") is False
    assert valid_imei("") is False
    assert valid_imei(None) is False


def test_resolve_uniqueid_uses_hardware_imei_without_touching_the_sequence():
    db = _db()
    uniqueid, source = asyncio.run(resolve_uniqueid(db, "888880000000001"))
    assert (uniqueid, source) == ("888880000000001", SOURCE_HARDWARE_IMEI)
    db.scalar.assert_not_awaited()


def test_resolve_uniqueid_falls_back_to_sequenced_imei():
    db = _db()
    db.scalar = AsyncMock(return_value=4)
    uniqueid, source = asyncio.run(resolve_uniqueid(db, ""))
    assert source == SOURCE_GENERATED
    assert len(uniqueid) == 15
    assert uniqueid == "99999" + "0000000004"


def test_device_creation_failure_deletes_the_user_and_writes_no_row():
    db = _db()
    traccar = _traccar()
    traccar.create_traccar_device = AsyncMock(
        side_effect=TraccarError("device creation failed")
    )

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(register_driver(_payload(), db, traccar))

    assert excinfo.value.status_code == 500
    # the user created before the failure is compensated...
    traccar.delete_user.assert_awaited_once_with(501)
    # ...nothing after the failure point ran, and nothing was written locally.
    traccar.delete_device.assert_not_awaited()
    traccar.link_permission.assert_not_awaited()
    db.add.assert_not_called()
    db.commit.assert_not_awaited()
    db.rollback.assert_awaited_once()


def test_permission_failure_deletes_both_traccar_objects():
    db = _db()
    traccar = _traccar()
    traccar.link_permission = AsyncMock(side_effect=TraccarError("permission failed"))

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(register_driver(_payload(), db, traccar))

    assert excinfo.value.status_code == 500
    traccar.delete_device.assert_awaited_once_with(702)
    traccar.delete_user.assert_awaited_once_with(501)
    db.add.assert_not_called()
    db.rollback.assert_awaited_once()


def test_existing_traccar_email_is_rejected_before_any_write():
    db = _db()
    traccar = _traccar()
    traccar.find_user_by_email = AsyncMock(return_value={"id": 1})

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(register_driver(_payload(), db, traccar))

    assert excinfo.value.status_code == 409
    traccar.create_user.assert_not_awaited()
    traccar.create_traccar_device.assert_not_awaited()
    db.add.assert_not_called()


def test_duplicate_local_email_never_burns_a_fallback_number():
    db = _db()
    db.scalar = AsyncMock(return_value=99)  # the local email lookup finds a row
    traccar = _traccar()

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(register_driver(_payload(imei=""), db, traccar))

    assert excinfo.value.status_code == 409
    assert db.scalar.await_count == 1
    traccar.find_user_by_email.assert_not_awaited()


def test_compensation_failure_does_not_replace_the_original_error():
    db = _db()
    traccar = _traccar()
    traccar.create_traccar_device = AsyncMock(
        side_effect=TraccarError("device creation failed")
    )
    traccar.delete_user = AsyncMock(side_effect=TraccarError("cleanup unreachable"))

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(register_driver(_payload(), db, traccar))

    assert excinfo.value.status_code == 500
    db.rollback.assert_awaited_once()


def test_successful_registration_shape():
    db = _db()
    traccar = _traccar()
    created = {}

    def _add(driver_obj):
        created["driver"] = driver_obj

    def _refresh(obj):
        obj.id = 12

    db.add = MagicMock(side_effect=_add)
    db.refresh = AsyncMock(side_effect=_refresh)

    result = asyncio.run(register_driver(_payload(), db, traccar))

    assert result["success"] is True
    assert result["provisioning"] == {
        "traccar_account": "created",
        "gps_device": "created",
        "state": "active",
    }
    assert result["traccar_user_id"] == 501
    assert result["traccar_device_id"] == 702
    assert result["device_uniqueid_source"] == SOURCE_HARDWARE_IMEI
    row = created["driver"]
    assert row.email == "rollback-test@example.com"
    assert row.device_uniqueid == "888880000000001"
    assert row.status == "active"
    # the stored credential is a bcrypt hash, never the plaintext password
    assert row.password_hash != "TestDriver2026!"
    assert row.password_hash.startswith("$2b$")
    assert len(row.password_hash) == 60
    db.commit.assert_awaited_once()
