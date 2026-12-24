"""Repository for User operations."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.db.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    """Repository for User operations."""

    def __init__(self, session: AsyncSession):
        super().__init__(session, User)

    async def get_by_telegram_id(self, telegram_id: int) -> User | None:
        """Get user by Telegram ID."""
        stmt = select(User).where(User.telegram_id == telegram_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_or_create_user(
        self, telegram_id: int, timezone: str = "Europe/Chisinau"
    ) -> User:
        """Get existing user or create new one."""
        user = await self.get_by_telegram_id(telegram_id)
        if user is None:
            # Use telegram_id as the primary key so handlers can pass from_user.id as user_id
            user = await self.create(id=telegram_id, telegram_id=telegram_id, timezone=timezone)
        return user

    async def update_timezone(self, user_id: int, timezone: str) -> User | None:
        """Update user's timezone."""
        return await self.update(user_id, timezone=timezone)

    async def update_settings(self, user_id: int, settings: dict) -> User | None:
        """Update user's settings (merged with existing)."""
        user = await self.get_by_id(user_id)
        if user:
            current = user.settings_json or {}
            current.update(settings)
            user.settings_json = current
            await self.session.flush()
            return user
        return None