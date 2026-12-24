"""API routes for iPhone Quick Capture (/api/v1/captures)."""
from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    status,
)
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.api.auth import get_current_user_id
from app.config import get_settings
from app.core.time import utcnow
from app.db.engine import get_session_factory
from app.db.models import CaptureSource, CaptureStatus, Device
from app.db.repositories.captures import CaptureRepository, DeviceRepository
from app.services.capture_processing import (
    CaptureProcessingService,
    create_device,
    list_devices,
    revoke_device,
)
from app.services.video_extraction import _extract_platform_video_id, detect_video_url

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/captures", tags=["captures"])

settings = get_settings()


# Shared MIME type validation logic (refactored from upload_original)
ALLOWED_AUDIO_TYPES = {
    "audio/m4a", "audio/mp4", "audio/x-m4a", "audio/aac", "audio/mpeg",
    "audio/mp3", "audio/wav", "audio/x-wav", "audio/ogg", "audio/webm",
    "audio/flac", "audio/x-flac",
}


def normalize_mime_type(mime_type: str | None) -> str:
    """Normalize and validate MIME type for audio uploads.

    iOS can report many audio container types (audio/m4a, audio/x-m4a,
    audio/mp4, audio/3gpp, audio/aac, audio/vnd.wave, ...). Accept anything in
    the ``audio/`` family, with parameters/case normalized, and the common
    octet-stream fallback; reject and log everything else.

    Returns the normalized MIME type.
    Raises HTTPException 415 for unsupported types.
    """
    base = (mime_type or "").split(";")[0].strip().lower()
    if base in ("", "application/octet-stream", "binary/octet-stream", "application/mp4"):
        return "audio/mp4"
    if base in ALLOWED_AUDIO_TYPES or base.startswith("audio/"):
        return base
    logger.warning("quick: unsupported audio mime type %r", mime_type)
    raise HTTPException(status_code=415, detail=f"Unsupported audio format: {mime_type}")


def validate_file_size(content: bytes) -> None:
    """Validate file size against settings limit.
    
    Raises HTTPException 413 if too large, 400 if empty.
    """
    if not content:
        raise HTTPException(status_code=400, detail="Empty request body")
    max_size = settings.CAPTURE_MAX_UPLOAD_MB * 1024 * 1024
    if len(content) > max_size:
        raise HTTPException(status_code=413, detail=f"File too large (max {settings.CAPTURE_MAX_UPLOAD_MB}MB)")


def parse_optional_duration(value: str | None) -> float | None:
    """Parse an optional duration sent by a shortcut; ignore unparseable values.

    iOS Shortcuts may send values like "2.5", "2,5" or "2 seconds" depending on
    how the field was built. Duration is metadata only, never reject the capture.
    """
    if value is None:
        return None
    raw = str(value).strip().replace(",", ".")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        digits = "".join(ch for ch in raw if ch.isdigit() or ch == ".")
        try:
            return float(digits) if digits else None
        except ValueError:
            return None


def parse_captured_at(value: str | None) -> datetime:
    """Parse ISO 8601 captured_at string, fallback to current UTC.

    Date-only or midnight values are treated as date-only artifacts (e.g. iOS
    Shortcuts Format Date set to Date only) and replaced with the current time,
    so captures do not all land at 00:00:00. Raises HTTPException 400 for
    invalid non-empty values.
    """
    if not value:
        return utcnow()
    raw = value.strip()
    try:
        normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid captured_at format (use ISO 8601)")

    if ":" not in raw or (
        parsed.hour == 0
        and parsed.minute == 0
        and parsed.second == 0
        and parsed.microsecond == 0
    ):
        logger.info("captured_at %r has no usable time component; using current time", raw)
        return utcnow()
    return parsed


# Device authentication dependency
async def verify_device_token(
    authorization: Annotated[str | None, Header()] = None,
) -> tuple[int, Device]:
    """Verify Bearer token and return (user_id, device)."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = authorization[7:]  # Remove "Bearer "
    token_hash = hashlib.sha256(token.encode()).hexdigest()

    async with get_session_factory()() as session:
        device_repo = DeviceRepository(session)
        device = await device_repo.get_by_token_hash(token_hash)
        if not device or not device.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or revoked device token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return device.user_id, device


# Capture registration (idempotent)
@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    summary="Register a new capture (idempotent by UUID)",
)
async def register_capture(
    request: Request,
    uuid: Annotated[str, Form(description="Client-generated UUID v4")],
    source: Annotated[str, Form(description="Capture source: 'voice' or 'text'")],
    captured_at: Annotated[str, Form(description="ISO 8601 timestamp from device")],
    device_token: Annotated[str | None, Form(description="Optional: device token for association")] = None,
    original_filename: Annotated[str | None, Form()] = None,
    text_content: Annotated[str | None, Form(description="Text content for text captures")] = None,
    mime_type: Annotated[str | None, Form()] = None,
    duration_seconds: Annotated[float | None, Form()] = None,
    auth: Annotated[tuple[int, Device] | None, Depends(verify_device_token)] = None,
) -> dict:
    """
    Register a capture intent. Idempotent by UUID.
    For voice: call this first, then PUT /{uuid}/original with audio file.
    For text: include text_content in this call.
    """
    user_id, _device = auth

    # Parse captured_at
    try:
        if captured_at.endswith("Z"):
            captured_at = captured_at[:-1] + "+00:00"
        captured_dt = datetime.fromisoformat(captured_at)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid captured_at format (use ISO 8601)")

    # Validate source
    if source not in ("voice", "text"):
        raise HTTPException(status_code=400, detail="source must be 'voice' or 'text'")

    # For text captures, require text_content
    if source == "text" and not text_content:
        raise HTTPException(status_code=400, detail="text_content required for text captures")

    # Detect a supported video URL in the text → route to video pipeline.
    resolved_source = source
    video_url: str | None = None
    video_platform: str | None = None
    video_external_id: str | None = None
    if source == "text" and text_content:
        detected = detect_video_url(text_content)
        if detected:
            video_url, video_platform = detected
            video_external_id = _extract_platform_video_id(video_url, video_platform)
            resolved_source = CaptureSource.VIDEO.value
            logger.info(
                "Video URL detected in text capture: platform=%s url=%s",
                video_platform,
                video_url,
            )

    # Use device from auth if not explicitly provided
    token_for_reg = device_token or (request.headers.get("Authorization", "").replace("Bearer ", "") if request.headers.get("Authorization") else None)

    async with get_session_factory()() as session:
        service = CaptureProcessingService(session)
        capture, is_new = await service.register_capture(
            user_id=user_id,
            capture_uuid=uuid,
            source=resolved_source,
            captured_at=captured_dt,
            device_token=token_for_reg,
            original_filename=original_filename,
            text_content=text_content,
            mime_type=mime_type,
            duration_seconds=duration_seconds,
            video_url=video_url,
            video_platform=video_platform,
            video_external_id=video_external_id,
        )
        await session.commit()

        return {
            "id": capture.id,
            "uuid": capture.uuid,
            "status": capture.status,
            "is_new": is_new,
            "message": "Capture registered" if is_new else "Capture already exists",
        }


def _first_nonempty(*values: str | None) -> str | None:
    for value in values:
        if value is not None and str(value).strip():
            return str(value)
    return None


async def parse_quick_request(request: Request) -> dict:
    """Parse a /quick request from form data or a raw audio body.

    Supports:
      - multipart/form-data with a `file` UploadFile (voice) or `text` field
      - application/x-www-form-urlencoded with `text`
      - raw binary body (Shortcuts "Request Body: File") with metadata in query
        parameters or X-Client-UUID / X-Captured-At headers (voice)

    Returns fields plus file_bytes (None if no file was sent, b"" if an empty
    file was uploaded), file_mime, and upload_filename.
    """
    content_type = (request.headers.get("content-type") or "").lower()
    fields: dict[str, str | None] = {
        "client_uuid": None,
        "uuid": None,
        "captured_at": None,
        "text": None,
        "text_content": None,
        "original_filename": None,
        "mime_type": None,
        "duration_seconds": None,
    }
    file_bytes: bytes | None = None
    file_mime: str | None = None
    upload_filename: str | None = None

    if content_type.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
        form = await request.form()
        for key in fields:
            value = form.get(key)
            if isinstance(value, str):
                fields[key] = value
        upload = form.get("file")
        if isinstance(upload, StarletteUploadFile):
            file_bytes = await upload.read()
            file_mime = upload.content_type or fields.get("mime_type")
            upload_filename = upload.filename
        elif isinstance(upload, str) and upload.strip():
            # Shortcuts Form rows configured as Text send the audio variable's
            # display name (e.g. "Audio Recording 2026-...") instead of bytes.
            logger.warning(
                "quick: 'file' field arrived as text (%r), not an uploaded file; "
                "use Request Body: File or a Form field of type File",
                upload[:80],
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "'file' must be an uploaded file, not text. In Shortcuts use "
                    "Request Body: File for voice captures, or set the Form field type to File."
                ),
            )
    else:
        body = await request.body()
        if body:
            file_bytes = body
            file_mime = content_type.split(";")[0].strip() or None
        qp = request.query_params
        fields = {
            "client_uuid": _first_nonempty(qp.get("client_uuid"), request.headers.get("x-client-uuid")),
            "uuid": _first_nonempty(qp.get("uuid"), request.headers.get("x-uuid")),
            "captured_at": _first_nonempty(qp.get("captured_at"), request.headers.get("x-captured-at")),
            "text": qp.get("text"),
            "text_content": qp.get("text_content"),
            "original_filename": _first_nonempty(qp.get("original_filename"), request.headers.get("x-original-filename")),
            "mime_type": _first_nonempty(qp.get("mime_type"), request.headers.get("x-mime-type")),
            "duration_seconds": _first_nonempty(qp.get("duration_seconds"), request.headers.get("x-duration-seconds")),
        }
        if file_mime and fields["mime_type"]:
            file_mime = fields["mime_type"]

    return {
        "fields": fields,
        "file_bytes": file_bytes,
        "file_mime": file_mime,
        "upload_filename": upload_filename,
    }


# Quick capture: single request to register + upload (voice) or register (text)
@router.post(
    "/quick",
    status_code=status.HTTP_200_OK,
    summary="Quick capture: register and optionally upload audio in one request",
)
async def quick_capture(
    request: Request,
    auth: Annotated[tuple[int, Device] | None, Depends(verify_device_token)] = None,
) -> dict:
    """
    Single-request capture endpoint for iPhone Shortcuts.

    - Voice: upload the original audio either as a multipart `file` field or as
      a raw request body (Request Body: File) with `client_uuid`/`captured_at`
      passed as query parameters or X-Client-UUID/X-Captured-At headers.
    - Text: send `text` (or legacy `text_content`) as form data.

    Tolerant to field naming: `client_uuid` (or legacy `uuid`), `text` (or
    legacy `text_content`), `duration_seconds` as any string. Idempotent by
    client_uuid (per user). If omitted, server generates one.

    Returns: {"id", "uuid", "status", "source", "is_new", "requeued"}
    """
    user_id, _device = auth
    parsed = await parse_quick_request(request)
    fields = parsed["fields"]

    # Generate UUID if not provided (accept legacy "uuid" field name too)
    raw_uuid = _first_nonempty(fields.get("client_uuid"), fields.get("uuid"))
    capture_uuid = raw_uuid.strip() if raw_uuid else str(uuid.uuid4())

    # Accept legacy "text_content" when "text" is absent/blank
    text_raw = fields.get("text")
    text_value = text_raw if text_raw is not None and text_raw.strip() else fields.get("text_content")
    duration_value = parse_optional_duration(fields.get("duration_seconds"))

    # Parse captured_at (fallback to now)
    captured_dt = parse_captured_at(fields.get("captured_at"))

    # Determine source and validate
    file_bytes: bytes | None = parsed["file_bytes"]
    has_file = file_bytes is not None
    has_text = text_value is not None and bool(text_value.strip())

    if not has_file and not has_text:
        raise HTTPException(status_code=400, detail="Either 'file' (voice) or 'text' must be provided")

    source = "voice" if has_file else "text"

    # Detect a supported video URL in the text → route to video pipeline.
    video_url: str | None = None
    video_platform: str | None = None
    video_external_id: str | None = None
    if source == "text" and has_text:
        detected = detect_video_url(text_value)
        if detected:
            video_url, video_platform = detected
            video_external_id = _extract_platform_video_id(video_url, video_platform)
            source = CaptureSource.VIDEO.value
            logger.info(
                "Video URL detected in quick capture: platform=%s url=%s",
                video_platform,
                video_url,
            )

    file_mime: str | None = None
    file_name: str | None = None
    if has_file:
        validate_file_size(file_bytes)
        file_mime = normalize_mime_type(parsed["file_mime"] or fields.get("mime_type"))
        file_name = fields.get("original_filename") or parsed["upload_filename"] or f"{capture_uuid}.m4a"

    async with get_session_factory()() as session:
        capture_repo = CaptureRepository(session)
        service = CaptureProcessingService(session)

        # Check for existing capture with same UUID (idempotency key)
        existing = await capture_repo.get_by_uuid(capture_uuid)

        terminal_statuses = {CaptureStatus.COMPLETED.value, CaptureStatus.ARCHIVED.value}
        # The worker also picks up these statuses, so resetting them to pending
        # would process the same capture twice. Return them untouched.
        in_flight_statuses = {
            CaptureStatus.TRANSCRIBING.value,
            CaptureStatus.EXTRACTING.value,
            CaptureStatus.VALIDATING.value,
            CaptureStatus.CREATING.value,
        }

        if existing and existing.user_id != user_id:
            raise HTTPException(status_code=409, detail="Capture UUID already in use")

        if existing:
            # Existing capture found for this user
            if existing.status in terminal_statuses or existing.status in in_flight_statuses:
                # Terminal or actively processing: return as-is, no reprocessing
                return {
                    "id": existing.id,
                    "uuid": existing.uuid,
                    "status": existing.status,
                    "source": existing.source,
                    "is_new": False,
                    "requeued": False,
                }

            if existing.source != source:
                raise HTTPException(
                    status_code=409,
                    detail=f"Capture UUID already registered with source '{existing.source}'",
                )

            # Non-terminal (pending/uploaded/failed/review): treat as retry/requeue
            is_new = False
            requeued = True

            if source == "voice" and has_file:
                # Voice retry: re-store original, set status to uploaded
                # upload_original requires status in (pending, uploaded), so reset if needed
                if existing.status not in (CaptureStatus.PENDING.value, CaptureStatus.UPLOADED.value):
                    await capture_repo.update_status(existing.id, CaptureStatus.PENDING.value, error_message=None)
                await service.upload_original(
                    capture_id=existing.id,
                    file_bytes=file_bytes,
                    original_filename=file_name,
                    mime_type=file_mime,
                )
                if duration_value is not None:
                    existing.duration_seconds = duration_value
                existing.mime_type = file_mime
            elif source == "text" and has_text:
                # Text retry: update text_content, set status to pending
                await capture_repo.update_status(existing.id, CaptureStatus.PENDING.value, error_message=None)
                existing.text_content = text_value
            elif source == CaptureSource.VIDEO.value:
                # Video retry: requeue the existing video capture.
                existing.status = CaptureStatus.PENDING.value
                existing.retry_count = 0
                existing.error_message = None
                existing.processing_started_at = None
                existing.processing_completed_at = None
            else:
                raise HTTPException(status_code=400, detail=f"'{source}' capture requires its payload")

            await session.commit()
            await session.refresh(existing)
            return {
                "id": existing.id,
                "uuid": existing.uuid,
                "status": existing.status,
                "source": existing.source,
                "is_new": is_new,
                "requeued": requeued,
            }

        # New capture: create via register_capture, then upload if voice
        device_token = request.headers.get("Authorization", "").replace("Bearer ", "") if request.headers.get("Authorization") else None

        capture, created = await service.register_capture(
            user_id=user_id,
            capture_uuid=capture_uuid,
            source=source,
            captured_at=captured_dt,
            device_token=device_token,
            original_filename=file_name,
            text_content=text_value if has_text else None,
            mime_type=file_mime,
            duration_seconds=duration_value,
            video_url=video_url,
            video_platform=video_platform,
            video_external_id=video_external_id,
        )

        if source == "voice" and has_file:
            await service.upload_original(
                capture_id=capture.id,
                file_bytes=file_bytes,
                original_filename=file_name,
                mime_type=file_mime,
            )

        await session.commit()
        await session.refresh(capture)

        return {
            "id": capture.id,
            "uuid": capture.uuid,
            "status": capture.status,
            "source": capture.source,
            "is_new": created,
            "requeued": False,
        }


# Upload original file (for voice captures)
@router.put(
    "/{uuid}/original",
    summary="Upload original audio file for a registered capture",
)
async def upload_original(
    uuid: str,
    request: Request,
    auth: Annotated[tuple[int, Device] | None, Depends(verify_device_token)] = None,
) -> dict:
    """
    Upload the original audio file.

    Accepts EITHER:
      - Raw binary body with `Content-Type: audio/*` (native Apple Shortcuts behaviour), OR
      - multipart/form-data with a `file` field (compatibility mode).

    Must be called after /register for voice captures.
    """
    user_id, _device = auth

    content_type = (request.headers.get("content-type") or "").lower()
    filename: str | None = None

    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="multipart upload requires a 'file' field",
            )
        content = await upload.read()
        filename = getattr(upload, "filename", None)
        mime_type = getattr(upload, "content_type", None) or "audio/mp4"
    else:
        # Raw binary body (Apple Shortcuts "Request Body: File")
        content = await request.body()
        # Strip any parameters like "; charset=..."
        mime_type = content_type.split(";")[0].strip() if content_type else "audio/mp4"

    validate_file_size(content)
    mime_type = normalize_mime_type(mime_type)

    async with get_session_factory()() as session:
        capture_repo = CaptureRepository(session)
        capture = await capture_repo.get_by_uuid(uuid)
        if not capture:
            raise HTTPException(status_code=404, detail="Capture not found")
        if capture.user_id != user_id:
            raise HTTPException(status_code=403, detail="Not your capture")
        if capture.source != "voice":
            raise HTTPException(status_code=400, detail="Original upload only for voice captures")
        if capture.status not in (CaptureStatus.PENDING.value, CaptureStatus.UPLOADED.value):
            raise HTTPException(status_code=409, detail=f"Capture already processed (status: {capture.status})")

        service = CaptureProcessingService(session)
        await service.upload_original(
            capture_id=capture.id,
            file_bytes=content,
            original_filename=filename or capture.original_filename or f"{uuid}.m4a",
            mime_type=mime_type,
        )
        await session.commit()

        return {"uuid": uuid, "status": "uploaded", "size": len(content)}


# Get capture status
@router.get(
    "/{uuid}/status",
    summary="Get capture processing status and results",
)
async def get_capture_status(
    uuid: str,
    auth: Annotated[tuple[int, Device] | None, Depends(verify_device_token)] = None,
) -> dict:
    """Get detailed capture status including processing runs and created entities."""
    user_id, _device = auth

    async with get_session_factory()() as session:
        capture_repo = CaptureRepository(session)
        capture = await capture_repo.get_by_uuid(uuid)
        if not capture:
            raise HTTPException(status_code=404, detail="Capture not found")
        if capture.user_id != user_id:
            raise HTTPException(status_code=403, detail="Not your capture")

        service = CaptureProcessingService(session)
        return await service.get_capture_status(capture.id)


# List captures
@router.get(
    "",
    summary="List captures with optional filters",
)
async def list_captures(
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    auth: Annotated[tuple[int, Device] | None, Depends(verify_device_token)] = None,
) -> dict:
    """List captures for the authenticated device/user."""
    user_id, _device = auth

    async with get_session_factory()() as session:
        capture_repo = CaptureRepository(session)
        if status_filter:
            captures = await capture_repo.get_all(
                user_id=user_id,
                status=status_filter,
                limit=limit,
                offset=offset,
                order_by="captured_at",
                descending=True,
            )
        else:
            captures = await capture_repo.get_all(
                user_id=user_id,
                limit=limit,
                offset=offset,
                order_by="captured_at",
                descending=True,
            )

        return {
            "captures": [
                {
                    "id": c.id,
                    "uuid": c.uuid,
                    "status": c.status,
                    "source": c.source,
                    "captured_at": c.captured_at.isoformat() if c.captured_at else None,
                    "original_filename": c.original_filename,
                    "original_size": c.original_size,
                    "duration_seconds": c.duration_seconds,
                    "retry_count": c.retry_count,
                    "error_message": c.error_message,
                }
                for c in captures
            ],
            "limit": limit,
            "offset": offset,
        }


# Retry failed capture
@router.post(
    "/{uuid}/retry",
    summary="Retry a failed or review capture",
)
async def retry_capture(
    uuid: str,
    auth: Annotated[tuple[int, Device] | None, Depends(verify_device_token)] = None,
) -> dict:
    """Retry processing a failed capture."""
    user_id, _device = auth

    async with get_session_factory()() as session:
        capture_repo = CaptureRepository(session)
        capture = await capture_repo.get_by_uuid(uuid)
        if not capture:
            raise HTTPException(status_code=404, detail="Capture not found")
        if capture.user_id != user_id:
            raise HTTPException(status_code=403, detail="Not your capture")

        service = CaptureProcessingService(session)
        await service.retry_capture(capture.id)
        await session.commit()

        return {"uuid": uuid, "status": "retrying"}


# Device management endpoints (owner only - uses Telegram auth)
@router.get(
    "/devices",
    summary="List registered devices (owner only)",
)
async def list_devices_endpoint(
    user_id: Annotated[int, Depends(get_current_user_id)],
) -> dict:
    """List all devices for the current user (Telegram auth)."""
    async with get_session_factory()() as session:
        devices = await list_devices(session, user_id)
        return {
            "devices": [
                {
                    "id": d.id,
                    "name": d.name,
                    "token_prefix": d.token_prefix,
                    "is_active": d.is_active,
                    "last_sync_at": d.last_sync_at.isoformat() if d.last_sync_at else None,
                    "created_at": d.created_at.isoformat() if d.created_at else None,
                    "revoked_at": d.revoked_at.isoformat() if d.revoked_at else None,
                }
                for d in devices
            ]
        }


@router.post(
    "/devices",
    status_code=status.HTTP_201_CREATED,
    summary="Register a new device (owner only)",
)
async def create_device_endpoint(
    user_id: Annotated[int, Depends(get_current_user_id)],
    name: Annotated[str, Body(embed=True)],
    token: Annotated[str | None, Body(embed=True, description="Optional: provide your own token")] = None,
) -> dict:
    """Register a new iPhone device. If token not provided, one will be generated."""
    import secrets
    if not token:
        token = secrets.token_urlsafe(32)  # 256-bit token

    async with get_session_factory()() as session:
        try:
            device = await create_device(session, user_id, name, token)
            await session.commit()
            return {
                "id": device.id,
                "name": device.name,
                "token": token,  # Only returned once!
                "token_prefix": device.token_prefix,
                "message": "Device registered. Save the token - it won't be shown again.",
            }
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))


@router.delete(
    "/devices/{device_id}",
    summary="Revoke a device (owner only)",
)
async def revoke_device_endpoint(
    device_id: int,
    user_id: Annotated[int, Depends(get_current_user_id)],
) -> dict:
    """Revoke a device token."""
    async with get_session_factory()() as session:
        success = await revoke_device(session, device_id, user_id)
        if not success:
            raise HTTPException(status_code=404, detail="Device not found")
        await session.commit()
        return {"message": "Device revoked"}


# Pending count (for badge/notifications)
@router.get(
    "/pending/count",
    summary="Get count of pending captures",
)
async def pending_count(
    auth: Annotated[tuple[int, Device] | None, Depends(verify_device_token)] = None,
) -> dict:
    """Get count of unprocessed captures for badge display."""
    user_id, _device = auth

    async with get_session_factory()() as session:
        capture_repo = CaptureRepository(session)
        count = await capture_repo.count_pending(user_id)
        return {"pending": count}