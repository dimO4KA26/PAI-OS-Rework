"""Bot initialization - Dispatcher, middlewares, handlers."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from app.bot.middlewares.auth import AuthMiddleware
from app.config import get_settings

settings = get_settings()
from app.db.engine import close_db
from app.workers.scheduler import start_scheduler, stop_scheduler

logger = logging.getLogger(__name__)


# Global bot and dispatcher instances
bot: Bot | None = None
dp: Dispatcher | None = None


async def create_bot() -> tuple[Bot, Dispatcher]:
    """Create and configure bot and dispatcher."""
    global bot, dp

    if not settings.bot_token:
        raise ValueError("BOT_TOKEN not configured")

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    public_url = (settings.PUBLIC_URL or "").strip().rstrip("/")
    if public_url.startswith("https://"):
        try:
            from aiogram.types import MenuButtonWebApp, WebAppInfo

            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="Приложение",
                    web_app=WebAppInfo(url=f"{public_url}/app2/"),
                )
            )
            logger.info("Mini App menu button configured: %s/app/?v=2", public_url)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not configure Mini App menu button: %s", exc)

    dp = Dispatcher(storage=MemoryStorage())

    # Register middlewares
    dp.message.middleware(AuthMiddleware())
    dp.callback_query.middleware(AuthMiddleware())

    # Register handlers (import here to avoid circular imports)
    from app.bot.handlers.callbacks import register_callback_handlers
    from app.bot.handlers.commands import register_handlers
    from app.bot.handlers.messages import register_message_handlers

    register_handlers(dp)
    register_message_handlers(dp)
    register_callback_handlers(dp)

    # Database is already initialized in main.py lifespan
    # Start scheduler
    await start_scheduler()

    logger.info("Bot initialized successfully")
    return bot, dp


async def shutdown_bot() -> None:
    """Gracefully shutdown bot and cleanup."""
    global bot, dp

    await stop_scheduler()

    if bot:
        await bot.session.close()
        bot = None

    await close_db()
    dp = None

    logger.info("Bot shutdown complete")


@asynccontextmanager
async def bot_lifespan():
    """Context manager for bot lifespan (for FastAPI integration)."""
    await create_bot()
    try:
        yield
    finally:
        await shutdown_bot()


def get_bot() -> Bot:
    """Get the global bot instance."""
    if bot is None:
        raise RuntimeError("Bot not initialized. Call create_bot() first.")
    return bot


def get_dispatcher() -> Dispatcher:
    """Get the global dispatcher instance."""
    if dp is None:
        raise RuntimeError("Dispatcher not initialized. Call create_bot() first.")
    return dp


def get_session_factory():
    """Get the global session factory (must be initialized first)."""
    from app.db.engine import get_session_factory as _get_session_factory
    return _get_session_factory()