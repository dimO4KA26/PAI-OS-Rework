"""Owner-only device registration."""

from fastapi import APIRouter, Depends, status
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
