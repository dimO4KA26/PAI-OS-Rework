"""Unified owner and device authentication dependencies."""

from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.router import AIRouter
from app.core.config import Settings, get_settings
from app.core.security import TelegramAuthError, verify_telegram_init_data
from app.core.time import utc_now
from app.db.engine import session_scope
from app.db.models import Device, User
from app.db.repositories import DeviceRepository, UserRepository


@dataclass(frozen=True)
class Principal:
    user: User
    kind: str
    device: Device | None = None

    @property
    def user_id(self) -> int:
        return self.user.id

    @property
    def device_id(self) -> int | None:
        return self.device.id if self.device else None


def get_app_settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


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


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = getattr(request.app.state, "session_factory", None)
    async with session_scope(factory) as session:
        yield session


def _init_data(request: Request) -> str | None:
    for name in (
        "x-telegram-init-data",
        "x-telegram-initdata",
        "x-init-data",
        "telegram-init-data",
    ):
        value = request.headers.get(name)
        if value:
            return value
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() in {"tma", "telegram"} and value:
        return value.strip()
    return None


def _bearer_token(request: Request) -> str | None:
    authorization = request.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


async def _owner_principal(
    request: Request, settings: Settings, session: AsyncSession
) -> Principal:
    raw = _init_data(request)
    if not raw or not settings.telegram_bot_token or settings.owner_telegram_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Telegram authentication required")
    try:
        identity = verify_telegram_init_data(
            raw,
            settings.telegram_bot_token,
            max_age_seconds=settings.init_data_max_age_seconds,
            future_skew_seconds=settings.init_data_future_skew_seconds,
        )
    except TelegramAuthError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid Telegram authentication"
        ) from exc
    if identity.telegram_id != settings.owner_telegram_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Owner access required")
    user = await UserRepository(session).get_or_create(
        identity.telegram_id,
        username=identity.username,
        first_name=identity.first_name,
        last_name=identity.last_name,
        is_owner=True,
    )
    return Principal(user=user, kind="owner")


async def _device_principal(
    request: Request, settings: Settings, session: AsyncSession
) -> Principal:
    token = _bearer_token(request)
    if not token or settings.owner_telegram_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Device authentication required")
    device = await DeviceRepository(session).get_by_token(token)
    if device is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid device token")
    user = await UserRepository(session).get(device.user_id)
    if user is None or user.telegram_id != settings.owner_telegram_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Owner device required")
    device.last_seen_at = utc_now()
    await session.flush()
    return Principal(user=user, kind="device", device=device)


async def require_owner_tg(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_session),
) -> Principal:
    return await _owner_principal(request, settings, session)


async def require_device(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_session),
) -> Principal:
    return await _device_principal(request, settings, session)


async def require_owner_or_device(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    session: AsyncSession = Depends(get_session),
) -> Principal:
    errors: list[HTTPException] = []
    if _init_data(request):
        try:
            return await _owner_principal(request, settings, session)
        except HTTPException as exc:
            errors.append(exc)
    if _bearer_token(request):
        try:
            return await _device_principal(request, settings, session)
        except HTTPException as exc:
            errors.append(exc)
    if errors:
        raise errors[0]
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Owner or device authentication required")
