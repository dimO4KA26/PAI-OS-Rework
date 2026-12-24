"""Authentication middleware - Strict owner-only access."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.core.security import check_owner_access

logger = logging.getLogger(__name__)


class AuthMiddleware(BaseMiddleware):
    """
    Middleware that enforces owner-only access.
    Rejects all messages/callbacks from non-owner Telegram IDs.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        # Extract user ID from event
        user_id = None
        if isinstance(event, (Message, CallbackQuery)):
            user_id = event.from_user.id if event.from_user else None

        if user_id is None:
            logger.warning("Event without user_id: %s", type(event).__name__)
            return

        # Check owner access
        if not check_owner_access(user_id):
            logger.warning("Access denied for user_id: %d", user_id)

            # Send polite denial message
            if isinstance(event, Message):
                await event.answer(
                    "🚫 <b>Доступ запрещен</b>\n\n"
                    "Этот бот предназначен для личного использования владельцем.\n"
                    "Если вы считаете, что это ошибка, проверьте OWNER_TELEGRAM_ID в настройках."
                )
            elif isinstance(event, CallbackQuery):
                await event.answer("🚫 Доступ запрещен", show_alert=True)
            return

        # Access granted - make sure the owner has a row in `users`
        try:
            from app.config import get_settings
            from app.db.engine import get_session_factory
            from app.db.repositories.users import UserRepository

            async with get_session_factory()() as session:
                await UserRepository(session).get_or_create_user(
                    telegram_id=user_id,
                    timezone=get_settings().TIMEZONE,
                )
        except RuntimeError:
            logger.warning("Database is not initialized; skipping user provisioning")

        # Access granted - proceed to handler
        return await handler(event, data)