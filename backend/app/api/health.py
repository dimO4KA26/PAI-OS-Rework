"""Health endpoint and build metadata."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.core.version import get_build_info

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str
    app_version: str
    APP_VERSION: str
    sha: str
    SHA: str
    date: str | None
    build_date: str | None


@router.get("/api/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    info = getattr(request.app.state, "build_info", None) or await get_build_info()
    return HealthResponse(
        version=info.version,
        app_version=info.version,
        APP_VERSION=info.version,
        sha=info.sha,
        SHA=info.sha,
        date=info.date,
        build_date=info.date,
    )
