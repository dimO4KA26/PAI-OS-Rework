"""Outbound Telegram transport (aiogram 3) and a narrow protocol for tests."""

import logging
from io import BytesIO
from typing import Protocol, runtime_checkable

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNotFound,
)
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.token import TokenValidationError, validate_token

from app.core.logging import mask_secrets
from app.services.uploads import UploadTooLargeError

logger = logging.getLogger(__name__)

_IGNORABLE_EDIT_ERRORS = (
    "message is not modified",
    "message to edit not found",
    "message can't be edited",
    "message identifier is not specified",
    "message_id_invalid",
    "chat not found",
)


def is_valid_bot_token(token: str | None) -> bool:
    if not token:
        return False
    try:
        return validate_token(token)
    except TokenValidationError:
        return False


def _is_ignorable_edit_error(exc: Exception) -> bool:
    if isinstance(exc, (TelegramNotFound, TelegramForbiddenError)):
        return True
    if isinstance(exc, TelegramBadRequest):
        detail = str(exc).lower()
        return any(marker in detail for marker in _IGNORABLE_EDIT_ERRORS)
    return False


@runtime_checkable
class BotGateway(Protocol):
    """Everything the bot needs from the Telegram API."""

    async def send_message(
        self, chat_id: int, text: str, *, reply_markup: object | None = None
    ) -> int | None: ...

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: object | None = None,
    ) -> bool: ...

    async def download_file(self, file_id: str, *, max_bytes: int) -> tuple[bytes, str | None]: ...

    async def set_webhook(self, url: str, secret_token: str) -> bool: ...


class AiogramGateway:
    """Real Telegram API gateway; never logs tokens, file contents or user text."""

    def __init__(self, token: str | None) -> None:
        self.bot = Bot(token=token if is_valid_bot_token(token) else "123:TEST")

    async def send_message(
        self, chat_id: int, text: str, *, reply_markup: InlineKeyboardMarkup | None = None
    ) -> int | None:
        message = await self.bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=reply_markup,
        )
        message_id = getattr(message, "message_id", None)
        return message_id if isinstance(message_id, int) else None

    async def edit_message_text(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        *,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> bool:
        try:
            await self.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                parse_mode="HTML",
                disable_web_page_preview=True,
                reply_markup=reply_markup,
            )
        except Exception as exc:
            if _is_ignorable_edit_error(exc):
                logger.debug(
                    "Ignored harmless Telegram edit error: %s", mask_secrets(str(exc))
                )
                return False
            raise
        return True

    async def download_file(self, file_id: str, *, max_bytes: int) -> tuple[bytes, str | None]:
        info = await self.bot.get_file(file_id)
        if info.file_size is not None and info.file_size > max_bytes:
            raise UploadTooLargeError("File is too large")
        buffer = BytesIO()
        await self.bot.download(info, destination=buffer)
        data = buffer.getvalue()
        if len(data) > max_bytes:
            raise UploadTooLargeError("File is too large")
        return data, info.file_path

    async def set_webhook(self, url: str, secret_token: str) -> bool:
        # drop_pending_updates=False: a restart must never discard
        # undelivered Telegram updates that arrived while we were down.
        return bool(
            await self.bot.set_webhook(
                url=url, secret_token=secret_token, drop_pending_updates=False
            )
        )

    async def close(self) -> None:
        await self.bot.session.close()
