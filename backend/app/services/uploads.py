"""Validated multipart uploads stored strictly inside data/uploads."""

import asyncio
import uuid
from dataclasses import dataclass
from pathlib import Path

from app.core.paths import ensure_capture_root, uploads_root, validate_capture_path

MAX_UPLOAD_BYTES = {"photo": 8 * 1024 * 1024, "voice": 15 * 1024 * 1024}

ALLOWED_MIME: dict[str, dict[str, str]] = {
    "photo": {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/heic": ".heic",
        "image/heif": ".heif",
    },
    "voice": {
        "audio/ogg": ".ogg",
        "audio/mpeg": ".mp3",
        "audio/mp4": ".m4a",
        "audio/m4a": ".m4a",
        "audio/x-m4a": ".m4a",
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
        "audio/webm": ".webm",
        "audio/aac": ".aac",
        "audio/opus": ".opus",
    },
}


class UploadError(ValueError):
    """Base upload failure; the API maps it to an HTTP status."""

    status_code = 400


class UnsupportedUploadError(UploadError):
    status_code = 415


class UploadTooLargeError(UploadError):
    status_code = 413


@dataclass(frozen=True)
class StoredUpload:
    kind: str
    path: Path
    mime_type: str
    size: int


def check_filename(filename: str | None) -> None:
    """Reject path traversal and odd names; the name is never used for storage."""
    if not filename:
        return
    if filename in {".", ".."} or any(char in filename for char in ("/", "\\", "\x00")):
        raise UploadError("Invalid file name")
    if any(part in {"..", "."} for part in filename.split("/")):
        raise UploadError("Invalid file name")


def normalize_mime(content_type: str | None) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def mime_from_suffix(kind: str, filename: str | None) -> str:
    """Infer the MIME type from the file name when the client sent none.

    iPhone Shortcuts can upload a voice memo as `Запись.m4a` with an empty
    Content-Type header; the extension is then the only hint we get.
    """
    suffix = Path(filename).suffix.lower() if filename else ""
    if not suffix:
        return ""
    for mime, extension in ALLOWED_MIME.get(kind, {}).items():
        if extension == suffix:
            return mime
    return ""


def validate_upload(kind: str, filename: str | None, content_type: str | None) -> tuple[str, str]:
    if kind not in ALLOWED_MIME:
        raise UploadError("Unknown upload kind")
    check_filename(filename)
    mime = normalize_mime(content_type) or mime_from_suffix(kind, filename)
    extension = ALLOWED_MIME[kind].get(mime)
    if extension is None:
        raise UnsupportedUploadError("Unsupported file type")
    suffix = Path(filename).suffix.lower() if filename else ""
    if suffix and suffix not in ALLOWED_MIME[kind].values():
        raise UnsupportedUploadError("File extension does not match its type")
    return mime, extension


def _write(path: Path, data: bytes) -> None:
    with path.open("xb") as handle:
        handle.write(data)


async def save_upload(
    kind: str,
    filename: str | None,
    content_type: str | None,
    data: bytes,
) -> StoredUpload:
    mime, extension = validate_upload(kind, filename, content_type)
    if not data:
        raise UploadError("File is empty")
    if len(data) > MAX_UPLOAD_BYTES[kind]:
        raise UploadTooLargeError("File is too large")
    root = await asyncio.to_thread(ensure_capture_root, uploads_root())
    target = Path(validate_capture_path(root / f"{uuid.uuid4().hex}{extension}"))
    await asyncio.to_thread(_write, target, data)
    return StoredUpload(kind=kind, path=target, mime_type=mime, size=len(data))
