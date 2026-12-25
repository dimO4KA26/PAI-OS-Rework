"""Outbound Telegram transport (aiogram 3) and a narrow protocol for tests."""

from io import BytesIO
from typing import Protocol, runtime_checkable

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.token import TokenValidationError, validate_token

from app.services.uploads import UploadTooLargeError


def is_valid_bot_token(token: str | None) -> bool:
    if not token:
        return False
    try:
        return validate_token(token)
    except TokenValidationError:
        return False


@runtime_checkable
class BotGateway(Protocol):
    """Everything the bot needs from the Telegram API."""

    async def send_message(
        self, chat_id: int, text: str, *, reply_markup: object | None = None
    ) -> None: ...

    async def download_file(self, file_id: str, *, max_bytes: int) -> tuple[bytes, str | None]: ...

    async def set_webhook(self, url: str, secret_token: str) -> bool: ...


class AiogramGateway:
    """Real Telegram API gateway; never logs tokens, file contents or user text."""

    def __init__(self, token: str | None) -> None:
        self.bot = Bot(token=token if is_valid_bot_token(token) else "123:TEST")

    async def send_message(
        self, chat_id: int, text: str, *, reply_markup: InlineKeyboardMarkup | None = None
    ) -> None:
        await self.bot.send_message(
            chat_id=chat_id,
            text=text,
            parse_mode="HTML",
            disable_web_page_preview=True,
            reply_markup=reply_markup,
        )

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
