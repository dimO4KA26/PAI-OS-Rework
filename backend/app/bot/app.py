"""Telegram bot application wired into FastAPI webhook and the scheduler."""

from collections.abc import Callable

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.types import Update

from app.ai import AIRouter
from app.core.config import Settings
from app.core.time import utc_now
from app.db.engine import session_scope
from app.db.repositories import CaptureRepository

from .formatting import bold, esc
from .gateway import AiogramGateway, BotGateway, is_valid_bot_token
from .handlers import create_router
from .state import PendingStateStore
from .status import send_initial_status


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
        """Move matured albums into the captures queue atomically.

        The album-to-Capture transfer and the pending_states cleanup
        commit in a single SQLite transaction (see
        ``PendingStateStore.transfer_due_albums``), so a crash can
        neither lose an album nor queue it twice. Owner notifications
        are sent only after that commit.
        """
        owner_id = self.settings.owner_telegram_id
        if owner_id is None:
            return 0
        transferred = await self.state.transfer_due_albums(
            owner_telegram_id=owner_id, now=now
        )
        if self.gateway is not None:
            for album in transferred:
                ids = await send_initial_status(
                    self.gateway,
                    owner_id,
                    "photo",
                    preview=album["caption"] or None,
                    count=album["count"],
                )
                capture_id = album.get("capture_id")
                if ids is not None and isinstance(capture_id, int):
                    async with session_scope(self.session_factory) as session:
                        await CaptureRepository(session).attach_status_message(
                            capture_id, ids[0], ids[1]
                        )
        return len(transferred)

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
