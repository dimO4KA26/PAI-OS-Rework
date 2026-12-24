"""Download and compress video thumbnails into local storage.

Platform thumbnail URLs (especially TikTok CDN links) expire, so the pipeline
fetches the preview once, resizes it to a small width with ffmpeg and stores it
under ``VIDEO_THUMBNAIL_DIR``. The Mini App then loads it from the local
``/media/thumbnails/<file>`` endpoint, keeping storage small and the card
preview stable.

All operations are best-effort: any failure returns ``None`` and callers keep
the remote thumbnail URL (or no preview at all).
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import httpx

from app.config import get_settings
from app.services.video_extraction import validate_video_url

logger = logging.getLogger(__name__)

# Hard cap on the raw (uncompressed) thumbnail download.
MAX_THUMBNAIL_DOWNLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

# Some platform CDNs reject requests without a browser-like User-Agent.
_DOWNLOAD_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}


def thumbnail_media_url(filename: str) -> str:
    """Return the public URL (or relative path) that serves a local thumbnail."""
    base = (get_settings().PUBLIC_URL or "").strip().rstrip("/")
    path = f"/media/thumbnails/{filename}"
    return f"{base}{path}" if base else path


def thumbnail_entry_image_url(thumbnail_ref: str | None) -> str | None:
    """Map the stored thumbnail reference (local path or remote URL) to an image URL.

    Remote URLs are returned as-is (fallback when local download failed);
    local paths are converted to the ``/media/thumbnails/<name>`` endpoint.
    """
    if not thumbnail_ref:
        return None
    ref = str(thumbnail_ref).strip()
    if not ref:
        return None
    if ref.startswith(("http://", "https://")):
        return ref
    filename = Path(ref).name
    if not filename:
        return None
    return thumbnail_media_url(filename)


def _probe_width(path: Path) -> int | None:
    """Return image width via ffprobe, or None if unavailable."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    raw = (result.stdout or "").strip().splitlines()
    if not raw:
        return None
    first = raw[0].split(",")[0].strip()
    try:
        return int(first)
    except ValueError:
        return None


def _compress_thumbnail(raw_path: Path, target: Path, max_width: int) -> bool:
    """Resize/compress ``raw_path`` to a small JPEG at ``target`` using ffmpeg."""
    width = _probe_width(raw_path)
    if width and width > max_width:
        vf = f"scale={max_width}:-2"
    else:
        # Ensure even dimensions for JPEG; do not upscale.
        vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    tmp_out = target.with_name(f".{target.stem}.tmp.jpg")
    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(raw_path),
                "-vf",
                vf,
                "-frames:v",
                "1",
                "-q:v",
                "5",
                "-map_metadata",
                "-1",
                str(tmp_out),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.warning("Thumbnail compression unavailable: %s", exc)
        tmp_out.unlink(missing_ok=True)
        return False
    if result.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size == 0:
        logger.warning("Thumbnail compression failed: %s", (result.stderr or "")[:300])
        tmp_out.unlink(missing_ok=True)
        return False
    tmp_out.replace(target)
    return True


async def _download_raw(url: str, raw_path: Path) -> tuple[bool, str]:
    """Stream-download ``url`` into ``raw_path`` with a size cap.

    Returns ``(ok, content_type)``.
    """
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0, connect=5.0),
            follow_redirects=True,
            headers=_DOWNLOAD_HEADERS,
        ) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                if ctype and not ctype.startswith("image/"):
                    logger.warning("Thumbnail URL returned non-image content: %s", ctype)
                    return False, ctype
                total = 0
                with open(raw_path, "wb") as fh:
                    async for chunk in resp.aiter_bytes(64 * 1024):
                        total += len(chunk)
                        if total > MAX_THUMBNAIL_DOWNLOAD_BYTES:
                            logger.warning("Thumbnail exceeds %d bytes, aborting", MAX_THUMBNAIL_DOWNLOAD_BYTES)
                            return False, ctype
                        fh.write(chunk)
        if not raw_path.exists() or raw_path.stat().st_size == 0:
            return False, ctype
        return True, ctype
    except (httpx.HTTPError, OSError) as exc:
        logger.warning("Thumbnail download failed: %s", exc)
        return False, ""


async def download_thumbnail(
    url: str,
    dest_dir: Path | str | None = None,
    name: str | None = None,
) -> Path | None:
    """Download ``url`` and store a small compressed JPEG in ``dest_dir``.

    Returns the local path on success, or ``None`` on any failure.
    Re-running for an existing file is idempotent (returns the cached file).
    """
    settings = get_settings()
    if not url or not validate_video_url(url):
        logger.info("Skipping thumbnail with unsafe or empty URL")
        return None

    directory = Path(dest_dir) if dest_dir is not None else Path(settings.VIDEO_THUMBNAIL_DIR)
    target = directory / (name or "thumbnail.jpg")
    if target.exists() and target.stat().st_size > 0:
        return target

    directory.mkdir(parents=True, exist_ok=True)
    raw_path = directory / f".{target.stem}.raw"
    try:
        ok, content_type = await _download_raw(url, raw_path)
        if not ok:
            raw_path.unlink(missing_ok=True)
            return None

        compressed = _compress_thumbnail(raw_path, target, settings.VIDEO_THUMBNAIL_MAX_WIDTH)
        if not compressed:
            # Fallback: keep a raw JPEG if ffmpeg is unavailable and it fits.
            max_bytes = settings.VIDEO_THUMBNAIL_MAX_SIZE_MB * 1024 * 1024
            if (
                content_type in ("image/jpeg", "image/jpg")
                and raw_path.stat().st_size <= max_bytes
            ):
                raw_path.replace(target)
                compressed = True

        max_size = settings.VIDEO_THUMBNAIL_MAX_SIZE_MB * 1024 * 1024
        if compressed and target.exists() and target.stat().st_size <= max_size:
            logger.info(
                "Saved thumbnail: %s (%d bytes)",
                target,
                target.stat().st_size,
            )
            return target

        target.unlink(missing_ok=True)
        return None
    finally:
        raw_path.unlink(missing_ok=True)
