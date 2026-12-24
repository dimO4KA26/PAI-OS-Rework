"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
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
    workouts,
)
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.version import get_build_info
from app.db.engine import create_engine, create_session_factory, ensure_database_directory
from app.workers.manager import WorkerManager


def create_app(
    settings: Settings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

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
        manager = WorkerManager(application.state.session_factory, settings, router)
        application.state.ai_router = router
        application.state.worker_manager = manager
        try:
            await manager.recover_stale_captures()
            manager.start()
            yield
        finally:
            await manager.stop()
            await router.aclose()
            if engine is not None:
                await engine.dispose()

    application = FastAPI(title="Personal AI OS", lifespan=lifespan)
    application.state.settings = settings
    if session_factory is not None:
        application.state.session_factory = session_factory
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
    return application


app = create_app()
