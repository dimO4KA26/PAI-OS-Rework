"""Capture intake for the «+» button and the iPhone Shortcut."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    Principal,
    get_session,
    require_owner_or_device,
    require_owner_tg,
)
from app.core.net import SSRFError, async_validate_external_url
from app.core.time import utc_now
from app.db.models import Capture
from app.db.repositories import CaptureRepository
from app.services.uploads import (
    MAX_UPLOAD_BYTES,
    UploadError,
    UploadTooLargeError,
    save_upload,
)
from app.services.video_platforms import is_supported_video_url

router = APIRouter(prefix="/api/v1/captures", tags=["captures"])

CaptureSource = Literal["text", "link", "video"]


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


@router.post("", response_model=CaptureOut, status_code=status.HTTP_201_CREATED)
@router.post(
    "/",
    response_model=CaptureOut,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
async def create_capture(
    payload: CaptureIn,
    principal: Principal = Depends(require_owner_or_device),
    session: AsyncSession = Depends(get_session),
) -> dict:
    data: dict = {}
    text = (payload.text or "").strip()
    if payload.source == "text":
        if not text:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "text is required")
        data["text"] = text
    else:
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
    if payload.title:
        data["title"] = payload.title.strip()
    capture = await CaptureRepository(session).create(principal.user_id, payload.source, data)
    return _out(capture)


@router.post("/upload", response_model=CaptureOut, status_code=status.HTTP_201_CREATED)
async def upload_capture(
    kind: Annotated[Literal["photo", "voice"], Form()],
    file: Annotated[UploadFile, File()],
    caption: Annotated[str | None, Form()] = None,
    text: Annotated[str | None, Form()] = None,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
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
