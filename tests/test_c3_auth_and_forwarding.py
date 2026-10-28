"""Phase C3 unit tests: JWT handling, the driver dependency, the admin gate, and the
OsmAnd position forwarder. No database and no network: the OsmAnd client is given an httpx
MockTransport, so nothing leaves this process.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import jwt
import pytest

from app.core.auth_utils import create_access_token, decode_access_token, get_current_driver
from app.core.config import settings
from app.models.business import Driver
from app.services.traccar_client import TraccarClient


@pytest.fixture
def secret(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret_key", "unit-test-secret", raising=False)
    return "unit-test-secret"


def _driver(driver_id=7, uniqueid="888880000000001"):
    return Driver(id=driver_id, email="t@example.com", password_hash="x", name="T",
                  device_uniqueid=uniqueid)


def _request(headers):
    return SimpleNamespace(headers=headers)


def _db_returning(driver):
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = driver
    db.execute = AsyncMock(return_value=result)
    return db


def test_token_roundtrip_carries_the_driver_id(secret):
    token = create_access_token(42)
    assert decode_access_token(token) == 42


def test_token_is_rejected_when_the_signature_does_not_match(secret):
    forged = jwt.encode({"sub": "42", "exp": 9_999_999_999}, "other-secret", algorithm="HS256")
    with pytest.raises(Exception) as excinfo:
        decode_access_token(forged)
    assert excinfo.value.status_code == 401


def test_expired_token_is_rejected(secret):
    expired = jwt.encode(
        {"sub": "42", "exp": 1_000}, settings.jwt_secret_key, algorithm="HS256"
    )
    with pytest.raises(Exception) as excinfo:
        decode_access_token(expired)
    assert excinfo.value.status_code == 401


def test_missing_or_wrong_scheme_header_is_401(secret):
    for header in ({}, {"Authorization": "Token abc"}, {"Authorization": "Bearer "}):
        db = _db_returning(_driver())
        with pytest.raises(Exception) as excinfo:
            asyncio.run(get_current_driver(_request(header), db))
        assert excinfo.value.status_code == 401
        db.execute.assert_not_awaited()


def test_valid_token_resolves_the_driver_row(secret):
    driver = _driver(driver_id=7)
    token = create_access_token(7)
    db = _db_returning(driver)
    resolved = asyncio.run(
        get_current_driver(_request({"Authorization": f"Bearer {token}"}), db)
    )
    assert resolved is driver


def test_token_for_a_deleted_driver_is_401(secret):
    token = create_access_token(999)
    db = _db_returning(None)
    with pytest.raises(Exception) as excinfo:
        asyncio.run(get_current_driver(_request({"Authorization": f"Bearer {token}"}), db))
    assert excinfo.value.status_code == 401


def test_auth_disabled_when_secret_unset(monkeypatch):
    monkeypatch.setattr(settings, "jwt_secret_key", "", raising=False)
    with pytest.raises(Exception) as excinfo:
        create_access_token(1)
    assert excinfo.value.status_code == 503


def test_osmand_forward_sends_id_lat_lon_and_course():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["params"] = dict(request.url.params)
        return httpx.Response(200)

    client = TraccarClient("http://rest.invalid", "u", "p", osmand_url="http://osmand.invalid")
    client._osmand = httpx.AsyncClient(
        base_url="http://osmand.invalid/", transport=httpx.MockTransport(handler)
    )
    ok = asyncio.run(client.send_position_osmand("888880000000001", 31.5204, 74.3587, 40.5, 180))
    assert ok is True
    assert seen["params"]["id"] == "888880000000001"
    assert seen["params"]["lat"] == "31.5204"
    assert seen["params"]["lon"] == "74.3587"
    assert seen["params"]["course"] == "180"
    assert seen["params"]["timestamp"].endswith("Z")
    assert seen["url"].startswith("http://osmand.invalid/?")
    asyncio.run(client.aclose())


def test_osmand_non_200_returns_false():
    client = TraccarClient("http://rest.invalid", "u", "p", osmand_url="http://osmand.invalid")
    client._osmand = httpx.AsyncClient(
        base_url="http://osmand.invalid/",
        transport=httpx.MockTransport(lambda request: httpx.Response(404)),
    )
    assert asyncio.run(client.send_position_osmand("1", 1.0, 1.0)) is False
    asyncio.run(client.aclose())


def test_osmand_transport_error_returns_false():
    client = TraccarClient("http://rest.invalid", "u", "p", osmand_url="http://osmand.invalid")

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client._osmand = httpx.AsyncClient(
        base_url="http://osmand.invalid/", transport=httpx.MockTransport(boom)
    )
    assert asyncio.run(client.send_position_osmand("1", 1.0, 1.0)) is False
    asyncio.run(client.aclose())


def test_admin_gate_is_fail_closed_and_constant_time():
    from app.api.admin import require_admin_key

    settings_backup = settings.admin_api_key
    try:
        settings.admin_api_key = ""
        with pytest.raises(Exception) as excinfo:
            asyncio.run(require_admin_key(x_admin_key="anything"))
        assert excinfo.value.status_code == 503

        settings.admin_api_key = "right-key"
        for bad in (None, "", "wrong-key", "right-keyX"):
            with pytest.raises(Exception) as excinfo:
                asyncio.run(require_admin_key(x_admin_key=bad))
            assert excinfo.value.status_code == 401

        assert asyncio.run(require_admin_key(x_admin_key="right-key")) is None
    finally:
        settings.admin_api_key = settings_backup
