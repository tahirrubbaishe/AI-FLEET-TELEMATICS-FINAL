"""Contracts for the admin portal routes (Phase C6)."""

from pydantic import BaseModel, model_validator


class _AssignTarget(BaseModel):
    """Where an assignment points: a registry row, or a Traccar device to mirror first.

    Exactly one key is accepted. Registry ids and Traccar device ids are separate sequences that
    genuinely overlap on this fleet, so a body carrying both has no safe reading; the caller picks
    the space. `device_id` is the Phase C14 path the Assign Vehicle modal uses.
    """

    vehicle_id: int | None = None
    device_id: int | None = None

    @model_validator(mode="after")
    def _exactly_one_target(self) -> "_AssignTarget":
        if (self.vehicle_id is None) == (self.device_id is None):
            raise ValueError("Provide exactly one of vehicle_id or device_id")
        return self


class PortalAssignRequest(_AssignTarget):
    """`POST /drivers/{driver_id}/assign`: `{vehicle_id: 16}` or `{device_id: 9257}`."""


class PortalAssignAllRequest(_AssignTarget):
    """`POST /drivers/assign`, which names the driver in the body instead of the path."""

    driver_id: int


class PortalLoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str = "ADMIN"
    name: str = "Administrator"


class PortalUnassignResponse(BaseModel):
    status: str = "unassigned"
    driver_id: int
    closed_assignments: int


class PortalAlertsMarkReadRequest(BaseModel):
    """`{alert_ids: [..]}` when one row is opened, `{all: true}` for the mark-all button."""

    alert_ids: list[int] | None = None
    all: bool = False


class PortalAlertActionRequest(BaseModel):
    """The body the C13 brief specifies for `POST /alerts/acknowledge` and `/alerts/dismiss`."""

    alert_id: int
