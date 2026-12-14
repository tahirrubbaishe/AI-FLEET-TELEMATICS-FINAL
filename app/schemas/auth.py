"""Request/response contracts for driver registration and login."""

from pydantic import BaseModel, EmailStr, Field


class DriverRegisterRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    phone: str | None = Field(default=None, max_length=30)
    imei: str | None = Field(default=None, max_length=40)


class ProvisioningState(BaseModel):
    traccar_account: str
    gps_device: str
    state: str


class DriverRegisterResponse(BaseModel):
    success: bool
    message: str
    provisioning: ProvisioningState
    driver_id: int
    traccar_user_id: int
    traccar_device_id: int
    device_uniqueid: str
    device_uniqueid_source: str


class DriverLoginRequest(BaseModel):
    email: EmailStr
    # No min_length here: a wrong-length candidate must fail on the hash comparison, not on
    # validation, so that probing for password length is not observable in the status code.
    password: str = Field(max_length=128)


class DriverLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    driver_id: int
    # Traccar credentials the phone needs to forward GPS to the OsmAnd listener (port 5055).
    # All three are nullable: a driver provisioned before Traccar integration has no device,
    # and the app treats a missing id as "skip forwarding" rather than an error.
    traccar_device_id: int | None = None
    traccar_unique_id: str | None = None
    traccar_url: str | None = None
