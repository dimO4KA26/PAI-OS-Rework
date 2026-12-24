"""Telegram webhook with fail-closed secret and single-owner checks."""

from aiogram import types
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import ValidationError

from app.api.deps import get_app_settings
from app.core.config import Settings
from app.core.security import verify_webhook_secret

router = APIRouter(tags=["bot"])

WEBHOOK_SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"


@router.post("/webhook", status_code=status.HTTP_200_OK)
async def telegram_webhook(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> Response:
    provided = request.headers.get(WEBHOOK_SECRET_HEADER)
    if not verify_webhook_secret(provided, settings.webhook_secret):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid webhook secret")

    try:
        payload = await request.json()
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid JSON body") from exc
    try:
        update = types.Update.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Telegram update") from exc

    event = update.event
    sender = getattr(event, "from_user", None)
    sender_id = getattr(sender, "id", None)
    if settings.owner_telegram_id is None or sender_id != settings.owner_telegram_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Owner access required")

    bot_app = getattr(request.app.state, "bot", None)
    if bot_app is None or bot_app.gateway is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Telegram bot is not configured")

    await bot_app.process_update(update)
    return Response(status_code=status.HTTP_200_OK)
