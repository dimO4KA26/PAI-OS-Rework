"""FastAPI application entry point with Telegram bot integration."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.api.captures import router as captures_router
from app.api.routes import router as api_router
from app.api.screentime import router as screentime_router
from app.api.workouts import router as workouts_router
from app.api.preferences import router as preferences_router
from app.api.habit_notes import router as habit_notes_router
from app.bot.loader import create_bot, get_bot, get_dispatcher, shutdown_bot
from app.config import get_settings
from app.db.engine import get_engine, get_session_factory, init_db
from app.db.repositories.captures import cleanup_orphaned_capture_children
from app.workers.capture_worker import start_capture_worker, stop_capture_worker
from app.workers.video_worker import start_video_worker, stop_video_worker
from app.workers.scheduler import is_scheduler_running

settings = get_settings()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan handler."""
    # Configure application logging (otherwise app INFO logs are dropped).
    from app.core.logging import configure_logging

    configure_logging(settings.LOG_LEVEL, settings.get_secret_values())
    logger.info("Starting Personal AI OS...")
    settings.ensure_runtime_dirs()

    # Initialize database
    await init_db()
    # Drop child rows left behind by manual SQL deletes before the worker runs.
    async with get_session_factory()() as session:
        orphan_links, orphan_runs = await cleanup_orphaned_capture_children(session)
    if orphan_links or orphan_runs:
        logger.warning(
            "Cleaned orphaned capture rows: %d entity links, %d processing runs",
            orphan_links,
            orphan_runs,
        )
    logger.info("Database initialized")

    # Create bot, register handlers and start the background scheduler
    bot, dp = await create_bot()

    # Start capture worker
    await start_capture_worker()
    logger.info("Capture worker started")

    # Start video worker
    await start_video_worker()
    logger.info("Video worker started")

    # Start Telegram long polling in a background task
    polling_task = asyncio.create_task(dp.start_polling(bot), name="telegram-polling")

    def _polling_done(task: asyncio.Task) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("Telegram polling stopped with error: %s", exc)

    polling_task.add_done_callback(_polling_done)
    app.state.polling_task = polling_task
    logger.info("Bot started (long polling)")

    yield

    # Shutdown
    logger.info("Shutting down...")
    await stop_capture_worker()
    logger.info("Capture worker stopped")
    await stop_video_worker()
    logger.info("Video worker stopped")
    polling_task.cancel()
    await asyncio.gather(polling_task, return_exceptions=True)
    await shutdown_bot()
    logger.info("Shutdown complete")


app = FastAPI(
    title="Personal AI OS",
    description="Telegram-first personal assistant with AI, tasks, reminders, and deterministic undo",
    version="0.3.0",
    lifespan=lifespan,
)
app.include_router(api_router)
app.include_router(captures_router)
app.include_router(screentime_router)
app.include_router(workouts_router)
app.include_router(preferences_router)
app.include_router(habit_notes_router)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Log 422 details (truncated) so failed Shortcuts requests are diagnosable."""
    def _brief(errors: list) -> list:
        out = []
        for err in errors:
            item = {"loc": err.get("loc"), "msg": err.get("msg"), "type": err.get("type")}
            inp = err.get("input")
            if inp is not None:
                text_val = str(inp)
                item["input"] = text_val[:80]
            out.append(item)
        return out

    brief = _brief(list(exc.errors()))
    logger.warning("422 on %s %s: %s", request.method, request.url.path, brief)
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(brief)})

STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.is_dir():
    app.mount("/app", StaticFiles(directory=STATIC_DIR, html=True), name="miniapp")
    app.mount("/app2", StaticFiles(directory=STATIC_DIR, html=True), name="miniapp2")


@app.get("/health")
async def health_check() -> JSONResponse:
    """Health check endpoint."""
    database_ok = False
    try:
        engine = get_engine()
        if engine is not None:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            database_ok = True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Health check: database unavailable: %s", exc)

    scheduler_ok = is_scheduler_running()
    healthy = database_ok and scheduler_ok

    return JSONResponse(
        status_code=200 if healthy else 503,
        content={
            "status": "ok" if healthy else "degraded",
            "database": "connected" if database_ok else "disconnected",
            "scheduler": "running" if scheduler_ok else "stopped",
            "service": "personal-ai-os",
            "version": "0.3.0",
        },
    )


@app.get("/")
async def root() -> JSONResponse:
    """Root endpoint."""
    return JSONResponse(
        content={
            "name": "Personal AI OS",
            "version": "0.3.0",
            "description": "Telegram-first personal assistant",
            "health": "/health",
            "miniapp": "/app/",
        }
    )


# Optional: Webhook endpoint for Telegram (if not using long-polling)
@app.post("/webhook")
async def webhook(update: dict):
    """Receive Telegram updates via webhook."""
    dp = get_dispatcher()
    from aiogram.types import Update

    await dp.feed_update(bot=get_bot(), update=Update.model_validate(update))
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.HOST,
        port=settings.PORT,
        log_level=settings.LOG_LEVEL.lower(),
        reload=False,
    )