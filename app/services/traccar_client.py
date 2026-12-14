"""Minimal Traccar REST client, authenticated with the JSESSIONID session cookie.

Only `get_server_info` and `get_positions` are read-only. The create/delete calls mutate
live Traccar state and are never invoked by the health endpoint.
"""

import logging
from datetime import datetime, timezone
from typing import Any

import httpx

log = logging.getLogger(__name__)


class TraccarError(RuntimeError):
    """Any non-recoverable Traccar transport or status failure."""


class TraccarClient:
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        timeout: float = 15.0,
        osmand_url: str | None = None,
    ) -> None:
        self._username = username
        self._password = password
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            follow_redirects=True,
        )
        # The OsmAnd protocol listener is a separate socket from the REST API, so it gets its
        # own client and never carries the admin session cookie.
        self._osmand = httpx.AsyncClient(
            base_url=(osmand_url or base_url).rstrip("/") + "/",
            timeout=timeout,
            follow_redirects=False,
        )
        self._logged_in = False

    async def aclose(self) -> None:
        await self._client.aclose()
        await self._osmand.aclose()

    async def login(self) -> None:
        # Traccar's session endpoint takes form-encoded credentials with an `email` field;
        # a JSON body is rejected with 415.
        response = await self._client.post(
            "/api/session",
            data={"email": self._username, "password": self._password},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if response.status_code != 200:
            raise TraccarError("traccar login rejected (status %d)" % response.status_code)
        self._logged_in = True

    async def _request(self, method: str, path: str, none_on_404: bool = False,
                       **kwargs: Any) -> Any:
        if not self._logged_in:
            await self.login()
        response = await self._client.request(method, path, **kwargs)
        if response.status_code == 401:
            # The session cookie can have been dropped (restart, expiry). Re-authenticate
            # once; a second 401 is a credential/permission problem, not a stale session,
            # so it is reported rather than retried around.
            log.info("traccar session rejected, re-authenticating once")
            self._logged_in = False
            await self.login()
            response = await self._client.request(method, path, **kwargs)
        if response.status_code == 404 and none_on_404:
            return None
        if response.status_code >= 400:
            raise TraccarError("%s %s -> status %d" % (method, path, response.status_code))
        return response.json() if response.content else None

    async def get_server_info(self) -> Any:
        return await self._request("GET", "/api/server")

    async def get_positions(self, device_id: int | None = None, limit: int = 10) -> Any:
        params: dict[str, Any] = {"limit": limit}
        if device_id is not None:
            params["deviceId"] = device_id
        return await self._request("GET", "/api/positions", params=params)

    async def find_user_by_email(self, email: str) -> dict[str, Any] | None:
        # Traccar has no server-side email filter, so the list is matched here. Case is
        # normalised because the local pre-check lowercases and Traccar stores what it got.
        users = await self._request("GET", "/api/users")
        target = email.strip().lower()
        for user in users or []:
            if str(user.get("email", "")).strip().lower() == target:
                return user
        return None

    async def find_device_by_unique_id(self, unique_id: str) -> dict[str, Any] | None:
        # `all=true` is required: without it the admin session only returns its own devices,
        # which would make an existing row look free and create a duplicate uniqueId.
        devices = await self._request("GET", "/api/devices", params={"all": "true"})
        for device in devices or []:
            if device.get("uniqueId") == unique_id:
                return device
        return None

    async def create_user(
        self,
        name: str,
        email: str,
        password: str,
        readonly: bool = False,
        device_limit: int = 1,
    ) -> Any:
        return await self._request(
            "POST",
            "/api/users",
            json={
                "name": name,
                "email": email,
                "password": password,
                "readonly": readonly,
                "deviceReadonly": False,
                "deviceLimit": device_limit,
                "userLimit": 0,
                "administrator": False,
            },
        )

    async def create_device(self, name: str, unique_id: str) -> Any:
        return await self._request(
            "POST", "/api/devices", json={"name": name, "uniqueId": unique_id}
        )

    async def create_traccar_device(self, driver_name: str, unique_id: str) -> Any:
        """Create a Traccar device for a driver (`POST /api/devices`).

        Same call as `create_device`, exposed under the name the driver-provisioning flow
        uses. The body is exactly `{"name": driver_name, "uniqueId": unique_id}` and the
        admin session cookie from `login()` is sent as the credential.
        """
        return await self.create_device(name=driver_name, unique_id=unique_id)

    async def link_permission(self, user_id: int, device_id: int) -> Any:
        return await self._request(
            "POST", "/api/permissions", json={"userId": user_id, "deviceId": device_id}
        )

    async def get_user(self, user_id: int) -> dict[str, Any] | None:
        """Return the account, or None when Traccar no longer has it (HTTP 404)."""
        return await self._request("GET", f"/api/users/{user_id}", none_on_404=True)

    async def delete_user(self, user_id: int) -> Any:
        # Path form, matching the old backend's proven cleanup call; the `?id=` query form is
        # not what Traccar's JAX-RS resource registers. A 404 is success for a delete: the
        # account is already gone, which is the outcome the caller wanted.
        return await self._request("DELETE", f"/api/users/{user_id}", none_on_404=True)

    async def delete_device(self, device_id: int) -> Any:
        # 404-tolerant like delete_user: a device that is already gone is the outcome the caller
        # wanted. Traccar does NOT remove a device when its owner account is deleted (verified
        # live in Phase C4), so this call has to be made on its own.
        return await self._request("DELETE", f"/api/devices/{device_id}", none_on_404=True)

    async def send_position_osmand(
        self,
        uniqueid: str,
        lat: float,
        lon: float,
        speed: float = 0,
        bearing: float = 0,
    ) -> bool:
        """Forward one position over Traccar's OsmAnd protocol; returns True on HTTP 200.

        `course` is sent alongside the brief's `bearing` because Traccar's OsmAnd parser reads
        the heading from `course`; the unrecognised `bearing` key is ignored by the parser.
        """
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        params = {
            "id": uniqueid,
            "lat": lat,
            "lon": lon,
            "speed": speed,
            "bearing": bearing,
            "course": bearing,
            "timestamp": timestamp,
            "valid": "true",
        }
        try:
            response = await self._osmand.get("/", params=params)
        except httpx.HTTPError as exc:
            log.warning(
                "[OSMAND] transport failure device=%s error=%s", uniqueid, type(exc).__name__
            )
            return False
        if response.status_code != 200:
            log.warning(
                "[OSMAND] device=%s lat=%s lon=%s -> status %d",
                uniqueid, lat, lon, response.status_code,
            )
            return False
        log.info("[OSMAND] forwarded device=%s lat=%s lon=%s", uniqueid, lat, lon)
        return True
