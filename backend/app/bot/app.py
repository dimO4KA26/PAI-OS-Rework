"""Telegram bot application wired into FastAPI webhook and the scheduler."""

from collections.abc import Callable

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.types import Update

from app.ai import AIRouter
from app.core.config import Settings
from app.core.time import utc_now
from app.db.engine import session_scope
from app.db.repositories import CaptureRepository, UserRepository

from .formatting import bold, esc
from .gateway import AiogramGateway, BotGateway, is_valid_bot_token
from .handlers import create_router
from .state import PendingStateStore


class OwnerOnlyMiddleware(BaseMiddleware):
    """Drop every update that is not from the configured single owner."""

    def __init__(self, bot_app: "TelegramBotApp") -> None:
        self.bot_app = bot_app

    async def __call__(self, handler, event, data):
        owner_id = self.bot_app.settings.owner_telegram_id
        user = getattr(event, "from_user", None)
        if owner_id is None or user is None or user.id != owner_id:
            return None
        data["bot_app"] = self.bot_app
        return await handler(event, data)


class TelegramBotApp:
    """Owns the aiogram dispatcher, persistent state and outbound gateway."""

    def __init__(
        self,
        settings: Settings,
        session_factory,
        ai_router: AIRouter | None = None,
        *,
        gateway: BotGateway | None = None,
        clock: Callable[[], object] = utc_now,
        album_settle_seconds: float = 1.0,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.ai_router = ai_router
        valid_token = is_valid_bot_token(settings.telegram_bot_token)
        self.gateway: BotGateway | None = gateway or (
            AiogramGateway(settings.telegram_bot_token) if valid_token else None
        )
        self.clock = clock
        self.album_settle_seconds = album_settle_seconds
        self.state = PendingStateStore(session_factory, clock=clock)
        # The Bot instance supplies aiogram's event.bot context; all actual I/O
        # goes through self.gateway so webhook processing stays offline-testable.
        self.bot = Bot(
            token=settings.telegram_bot_token if valid_token else "123:TEST"
        )
        self.dispatcher = Dispatcher()
        self.dispatcher.message.outer_middleware(OwnerOnlyMiddleware(self))
        self.dispatcher.include_router(create_router())

    async def process_update(self, update: Update) -> None:
        await self.dispatcher.feed_update(self.bot, update)

    async def finalize_due_albums(self, *, now=None) -> int:
        """Create one photo Capture per matured album stored in pending_states."""
        albums = await self.state.claim_due_albums(now=now)
        owner_id = self.settings.owner_telegram_id
        for album in albums:
            items = list((album.get("payload") or {}).get("items") or [])
            if not items or owner_id is None:
                continue
            caption = str((album.get("payload") or {}).get("caption") or "")
            async with session_scope(self.session_factory) as session:
                user = await UserRepository(session).get_or_create(owner_id, is_owner=True)
                await CaptureRepository(session).create(
                    user.id, "photo", {"images": items, "caption": caption}
                )
            if self.gateway is not None:
                count = bold(f"{len(items)} фото")
                preview = f": {esc(caption[:120])}" if caption else ""
                await self.gateway.send_message(owner_id, f"Принял {count} в очередь{preview}.")
        return len(albums)

    async def send_review(self, week_start: object, week_end: object, summary: str) -> None:
        """Send an escaped weekly review to the owner."""
        owner_id = self.settings.owner_telegram_id
        if owner_id is None or self.gateway is None:
            return
        text = (
            f"{bold('Еженедельный обзор')} "
            f"({esc(week_start.isoformat())} — {esc(week_end.isoformat())})\n\n"
            f"{esc(summary)}"
        )
        await self.gateway.send_message(owner_id, text)

    async def setup_webhook(self) -> bool:
        url = self.settings.public_base_url
        secret = self.settings.webhook_secret
        if not (url and secret and self.gateway):
            return False
        target = f"{url.rstrip('/')}/webhook"
        return await self.gateway.set_webhook(target, secret)

    async def close(self) -> None:
        await self.bot.session.close()
        close = getattr(self.gateway, "close", None)
        if close is not None:
            await close()
