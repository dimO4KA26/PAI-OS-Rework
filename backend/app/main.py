"""FastAPI application entry point."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai import AIRouter
from app.api import (
    captures,
    devices,
    entries,
    habits,
    health,
    screen_time,
    tasks,
    today,
    webhook,
    workouts,
)
from app.bot.app import TelegramBotApp
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, mask_secrets
from app.core.version import get_build_info
from app.db.engine import create_engine, create_session_factory, ensure_database_directory
from app.workers.manager import WorkerManager

logger = logging.getLogger(__name__)

_CORS_HEADERS = [
    "Content-Type",
    "Authorization",
    "X-Telegram-Init-Data",
    "X-Telegram-InitData",
    "X-Init-Data",
    "Telegram-Init-Data",
]
_CORS_METHODS = ["GET", "POST", "PATCH", "DELETE", "OPTIONS"]
_DEV_CORS_ORIGIN_REGEX = r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$|^https://[a-z0-9-]+\.e2b\.app$"


def _cors_options(settings: Settings) -> dict[str, object]:
    origins: list[str] = []
    if settings.public_base_url:
        base = settings.public_base_url.strip().rstrip("/")
        if base:
            origins.append(base)
    if settings.cors_origins:
        for raw in settings.cors_origins.split(","):
            cleaned = raw.strip().rstrip("/")
            if cleaned and cleaned not in origins:
                origins.append(cleaned)
    allow_origin_regex: str | None = None
    if settings.app_env.lower() == "development":
        for dev_origin in ("http://localhost:5173", "http://127.0.0.1:5173", "https://web.telegram.org"):
            if dev_origin not in origins:
                origins.append(dev_origin)
        allow_origin_regex = _DEV_CORS_ORIGIN_REGEX
    return {
        "allow_origins": origins,
        "allow_origin_regex": allow_origin_regex,
        "allow_credentials": False,
        "allow_methods": _CORS_METHODS,
        "allow_headers": _CORS_HEADERS,
    }


def create_app(
    settings: Settings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    def _build_bot(factory, ai_router: AIRouter | None = None) -> TelegramBotApp | None:
        if not settings.telegram_bot_token:
            return None
        return TelegramBotApp(settings, factory, ai_router)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        engine = None
        if session_factory is None:
            await ensure_database_directory(settings.database_url)
            engine = create_engine(settings.database_url)
            application.state.session_factory = create_session_factory(engine)
        else:
            application.state.session_factory = session_factory
        application.state.build_info = await get_build_info()
        router = AIRouter(settings)
        if application.state.bot is None:
            application.state.bot = _build_bot(application.state.session_factory, router)
        bot = application.state.bot
        if bot is not None:
            bot.ai_router = router
        manager = WorkerManager(
            application.state.session_factory, settings, router, bot_app=bot
        )
        application.state.ai_router = router
        application.state.worker_manager = manager
        try:
            await manager.recover_stale_captures()
            if bot is not None and bot.gateway is not None:
                try:
                    await bot.setup_webhook()
                except Exception as exc:
                    logger.warning("Telegram webhook setup skipped: %s", mask_secrets(str(exc)))
            manager.start()
            yield
        finally:
            await manager.stop()
            await router.aclose()
            if bot is not None:
                await bot.close()
            if engine is not None:
                await engine.dispose()

    is_production = settings.app_env.strip().lower() == "production"
    application = FastAPI(
        title="Personal AI OS",
        lifespan=lifespan,
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
    )
    application.add_middleware(CORSMiddleware, **_cors_options(settings))
    application.state.settings = settings
    application.state.bot = None
    if session_factory is not None:
        application.state.session_factory = session_factory
        application.state.bot = _build_bot(session_factory)
    application.include_router(health.router)
    application.include_router(devices.router)
    application.include_router(tasks.router)
    application.include_router(habits.router)
    application.include_router(today.router)
    application.include_router(screen_time.router)
    application.include_router(entries.router)
    application.include_router(captures.router)
    application.include_router(workouts.exercises_router)
    application.include_router(workouts.sessions_router)
    application.include_router(webhook.router)
    return application


app = create_app()
