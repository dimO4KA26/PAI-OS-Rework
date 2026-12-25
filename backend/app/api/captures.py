"""Capture intake for the «+» button and the iPhone Shortcut."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    Principal,
    get_app_settings,
    get_session,
    require_owner_or_device,
    require_owner_tg,
)
from app.bot.status import send_initial_status, status_fields
from app.core.config import Settings
from app.core.net import SSRFError, async_validate_external_url
from app.core.time import utc_now
from app.db.models import Capture
from app.db.repositories import CaptureRepository
from app.services.text_urls import extract_urls
from app.services.uploads import (
    MAX_UPLOAD_BYTES,
    UploadError,
    UploadTooLargeError,
    save_upload,
)
from app.services.video_platforms import is_supported_video_url

router = APIRouter(prefix="/api/v1/captures", tags=["captures"])

CaptureSource = Literal["auto", "text", "link", "video"]


class CaptureIn(BaseModel):
    source: CaptureSource
    text: str | None = Field(default=None, max_length=20_000)
    url: str | None = Field(default=None, max_length=2048)
    title: str | None = Field(default=None, max_length=512)


class CaptureOut(BaseModel):
    id: int
    source: str
    status: str
    error: str | None = None
    result: dict | None = None
    created_at: datetime
    updated_at: datetime


def _out(capture: Capture) -> dict:
    result = (capture.payload or {}).get("result")
    return {
        "id": capture.id,
        "source": capture.source,
        "status": capture.status,
        "error": capture.error,
        "result": result if isinstance(result, dict) else None,
        "created_at": capture.created_at,
        "updated_at": capture.updated_at,
    }


async def _owned_capture(session: AsyncSession, capture_id: int, user_id: int) -> Capture:
    capture = await CaptureRepository(session).get(capture_id)
    if capture is None or capture.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Capture not found")
    return capture


async def _safe_url(url: str | None) -> str:
    if not url or not url.strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "URL is required")
    try:
        return await async_validate_external_url(url.strip())
    except SSRFError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "URL is not allowed") from exc


async def _explicit_source(payload: CaptureIn, text: str) -> tuple[str, dict]:
    """Route a capture with an explicit source ("text"/"link"/"video")."""
    data: dict = {}
    if payload.source == "text":
        if not text:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "text is required")
        data["text"] = text
        return "text", data
    safe_url = await _safe_url(payload.url)
    if payload.source == "video" and not is_supported_video_url(safe_url):
        # Same whitelist the Telegram bot uses; generic links stay
        # available as source="link" but never enter the video pipeline.
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Unsupported video platform",
        )
    data["url"] = safe_url
    if text:
        data["text"] = text
    return payload.source, data


async def _auto_source(payload: CaptureIn, text: str) -> tuple[str, dict]:
    """Route an "auto" capture by what the text actually contains.

    A video platform URL always lands in the video pipeline, another valid
    URL becomes a plain link, and anything else is plain text (handled by
    the existing async classifier).
    """
    urls = extract_urls(text)
    # A video-platform URL always lands in the video pipeline.
    video_url = next((url for url in urls if is_supported_video_url(url)), None)
    if video_url is not None:
        safe_url = await _safe_url(video_url)
        if not is_supported_video_url(safe_url):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Unsupported video platform",
            )
        data = {"url": safe_url}
        if text:
            data["text"] = text
        return "video", data
    # Any other URL in the text wins over an explicit url parameter.
    if urls:
        safe_url = await _safe_url(urls[0])
        data = {"url": safe_url}
        if text:
            data["text"] = text
        return "link", data
    # No URL in the text: fall back to an explicit url parameter.
    if payload.url and payload.url.strip():
        safe_url = await _safe_url(payload.url)
        data = {"url": safe_url}
        if text:
            data["text"] = text
        return "link", data
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "text is required")
    return "text", {"text": text}


async def _attach_initial_status(
    request: Request,
    settings: Settings,
    source: str,
    payload: dict,
    *,
    preview: str | None = None,
) -> dict:
    """Send the single live status message to the owner and record its IDs."""
    bot = getattr(request.app.state, "bot", None)
    gateway = getattr(bot, "gateway", None) if bot is not None else None
    ids = await send_initial_status(
        gateway, settings.owner_telegram_id, source, preview=preview
    )
    payload.update(status_fields(ids))
    return payload


@router.post("", response_model=CaptureOut, status_code=status.HTTP_201_CREATED)
@router.post(
    "/",
    response_model=CaptureOut,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
async def create_capture(
    payload: CaptureIn,
    request: Request,
    principal: Principal = Depends(require_owner_or_device),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    text = (payload.text or "").strip()
    if payload.source == "auto":
        routed_source, data = await _auto_source(payload, text)
    else:
        routed_source, data = await _explicit_source(payload, text)
    if payload.title:
        data["title"] = payload.title.strip()
    preview = (
        data.get("text")
        if routed_source == "text"
        else (data.get("title") or data.get("url"))
    )
    await _attach_initial_status(request, settings, routed_source, data, preview=preview)
    capture = await CaptureRepository(session).create(principal.user_id, routed_source, data)
    return _out(capture)


@router.post("/upload", response_model=CaptureOut, status_code=status.HTTP_201_CREATED)
async def upload_capture(
    request: Request,
    kind: Annotated[Literal["photo", "voice"], Form()],
    file: Annotated[UploadFile, File()],
    caption: Annotated[str | None, Form()] = None,
    text: Annotated[str | None, Form()] = None,
    principal: Principal = Depends(require_owner_or_device),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_app_settings),
) -> dict:
    data = await file.read(MAX_UPLOAD_BYTES[kind] + 1)
    if len(data) > MAX_UPLOAD_BYTES[kind]:
        raise HTTPException(413, "File is too large")
    try:
        stored = await save_upload(kind, file.filename, file.content_type, data)
    except UploadTooLargeError as exc:
        raise HTTPException(413, str(exc)) from exc
    except UploadError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc
    note = (caption or text or "").strip()
    if kind == "photo":
        payload = {
            "image_path": str(stored.path),
            "mime_type": stored.mime_type,
            "caption": note,
        }
    else:
        payload = {
            "audio": {
                "path": str(stored.path),
                "mime_type": stored.mime_type,
                "filename": f"voice{stored.path.suffix}",
            },
            "caption": note,
        }
    await _attach_initial_status(request, settings, kind, payload, preview=note or None)
    try:
        capture = await CaptureRepository(session).create(principal.user_id, kind, payload)
    except Exception:
        stored.path.unlink(missing_ok=True)
        raise
    return _out(capture)


@router.get("/{capture_id}", response_model=CaptureOut)
async def get_capture(
    capture_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return _out(await _owned_capture(session, capture_id, principal.user_id))


@router.post("/{capture_id}/enrich", response_model=CaptureOut)
async def enrich_capture(
    capture_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> dict:
    capture = await _owned_capture(session, capture_id, principal.user_id)
    if capture.source != "video":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only video captures can be re-enriched"
        )
    if capture.status == "processing":
        raise HTTPException(status.HTTP_409_CONFLICT, "Capture is already processing")
    if not (capture.payload or {}).get("url"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Only URL video captures can be re-enriched",
        )
    capture.status = "pending"
    capture.error = None
    capture.started_at = None
    capture.finished_at = None
    capture.updated_at = utc_now()
    await session.flush()
    return _out(capture)
