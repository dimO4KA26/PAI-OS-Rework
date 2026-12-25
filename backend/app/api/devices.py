"""Owner-only device registration, revocation and token rotation."""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Principal, get_session, require_owner_tg
from app.db.repositories import DeviceRepository

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])


class DeviceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    platform: str | None = Field(default=None, max_length=32)


class DeviceRegistered(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    platform: str | None
    token: str


@router.post("", response_model=DeviceRegistered, status_code=status.HTTP_201_CREATED)
@router.post(
    "/",
    response_model=DeviceRegistered,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
async def register_device(
    payload: DeviceCreate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> DeviceRegistered:
    repository = DeviceRepository(session)
    device = await repository.register(principal.user_id, payload.name, payload.platform)
    token = await repository.issue_token(device)
    return DeviceRegistered(id=device.id, name=device.name, platform=device.platform, token=token)


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_device(
    device_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> None:
    """Revoke a device token immediately; unknown ids look like missing devices."""
    if not await DeviceRepository(session).revoke(device_id, principal.user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")


@router.post("/{device_id}/rotate", response_model=DeviceRegistered)
async def rotate_device(
    device_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> DeviceRegistered:
    """Revoke the current token and issue a fresh one, returned exactly once.

    Revoke and reissue run in the same session transaction, so the old
    token stops working the moment the new hash is committed. Only the
    SHA-256 hash of the new token is stored.
    """
    repository = DeviceRepository(session)
    device = await repository.get(device_id, principal.user_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    await repository.revoke(device_id, principal.user_id)
    token = await repository.issue_token(device)
    return DeviceRegistered(id=device.id, name=device.name, platform=device.platform, token=token)
