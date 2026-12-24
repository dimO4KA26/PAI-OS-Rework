"""Owner-only Today screen API: facts plus cached AI day summary."""

from datetime import datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.router import AIRouter
from app.api.deps import Principal, get_app_settings, get_session, require_owner_tg
from app.api.tasks import TaskOut
from app.core.config import Settings
from app.services.today_summary import TodaySummaryService

router = APIRouter(prefix="/api/v1/today", tags=["today"])


async def get_ai_router(request: Request, settings: Settings = Depends(get_app_settings)):
    """Return the app AI router; build (and close) a temporary one in tests."""
    router_obj = getattr(request.app.state, "ai_router", None)
    if router_obj is not None:
        yield router_obj
        return
    temporary = AIRouter(settings)
    try:
        yield temporary
    finally:
        await temporary.aclose()


class ScreenTimeToday(BaseModel):
    total_seconds: int = 0
    reports_count: int = 0
    has_data: bool = False


class HabitTodayOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    is_active: bool = True
    done_today: bool = False


class TodayOut(BaseModel):
    date: str
    timezone: str
    tasks: list[TaskOut] = []
    tasks_total: int = 0
    total_today: int = 0
    tasks_done: int = 0
    done_today: int = 0
    percent_done: float = 0.0
    screen_time: ScreenTimeToday
    habits: list[HabitTodayOut] = []
    habits_total: int = 0
    habits_done: int = 0
    data_version: str | None = None
    ai_summary: str | None = None
    ai_generated_at: datetime | None = None
    ai_data_version: str | None = None
    ai_cached: bool = False
    ai_stale: bool = False
    ai_available: bool | None = None
    ai_error: str | None = None


@router.get("/summary", response_model=TodayOut)
async def today_summary(
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    service = TodaySummaryService(session, timezone=settings.timezone)
    return await service.get_summary(principal.user_id)


@router.post("/summary/refresh", response_model=TodayOut)
async def refresh_today_summary(
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
    ai_router=Depends(get_ai_router),
) -> dict:
    service = TodaySummaryService(session, timezone=settings.timezone, ai_router=ai_router)
    return await service.refresh_summary(principal.user_id)
