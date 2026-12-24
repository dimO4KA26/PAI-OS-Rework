"""Device repository; plaintext tokens are never stored."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import generate_device_token, hash_device_token
from app.core.time import utc_now
from app.db.models import Device


class DeviceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def register(
        self,
        user_id: int,
        name: str,
        platform: str | None = None,
        *,
        token: str | None = None,
    ) -> Device:
        device = Device(
            user_id=user_id,
            name=name,
            platform=platform,
            token_hash=hash_device_token(token) if token else None,
        )
        self.session.add(device)
        await self.session.flush()
        return device

    async def issue_token(self, device: Device) -> str:
        token = generate_device_token()
        device.token_hash = hash_device_token(token)
        device.revoked_at = None
        await self.session.flush()
        return token

    async def get(self, device_id: int, user_id: int) -> Device | None:
        return await self.session.scalar(
            select(Device).where(Device.id == device_id, Device.user_id == user_id)
        )

    async def get_by_token(self, token: str) -> Device | None:
        if not token:
            return None
        return await self.session.scalar(
            select(Device).where(
                Device.token_hash == hash_device_token(token), Device.revoked_at.is_(None)
            )
        )

    async def list_for_user(self, user_id: int) -> list[Device]:
        result = await self.session.scalars(
            select(Device)
            .where(Device.user_id == user_id)
            .order_by(Device.created_at.desc(), Device.id.desc())
        )
        return list(result.all())

    async def revoke(self, device_id: int, user_id: int) -> bool:
        device = await self.get(device_id, user_id)
        if device is None:
            return False
        device.revoked_at = utc_now()
        await self.session.flush()
        return True
