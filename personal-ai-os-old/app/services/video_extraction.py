"""Server-side video link extraction using yt-dlp.

Handles:
- URL validation and SSRF protection (rejects localhost/private/internal targets)
- Metadata + audio extraction via yt-dlp
- Controlled yt-dlp auto-update with a file lock when an extractor is outdated
- Optional cookie-file authentication (disabled by default, never exposed)
- Classification of extraction errors into actionable categories
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import socket
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()

# fcntl is Unix-only; provide a no-op fallback on Windows so the module
# imports everywhere (the file lock only matters on the Linux server).
try:
    import fcntl  # type: ignore

    HAS_FCNTL = True
except ImportError:  # pragma: no cover - Windows / non-Unix
    fcntl = None  # type: ignore[assignment]
    HAS_FCNTL = False

# ---------------------------------------------------------------------------
# SSRF / URL safety
# ---------------------------------------------------------------------------

_PRIVATE_IP_NETWORKS = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),  # link-local
]

_ALLOWED_SCHEMES = {"http", "https"}

# yt-dlp error patterns that suggest an outdated extractor / compatibility issue.
_OUTDATED_EXTRACTOR_PATTERNS = [
    re.compile(r"unable to extract", re.IGNORECASE),
    re.compile(r"extract.*error", re.IGNORECASE),
    re.compile(r"this video is unavailable", re.IGNORECASE),
    re.compile(r"sign in to confirm", re.IGNORECASE),
    re.compile(r"video unavailable", re.IGNORECASE),
    re.compile(r"HTTP Error 403", re.IGNORECASE),
    re.compile(r"HTTP Error 429", re.IGNORECASE),
    re.compile(r"ExtractorError", re.IGNORECASE),
]

# Video platform host patterns for URL detection in free text.
_VIDEO_PLATFORM_HOSTS = {
    "youtube": ("youtube.com", "youtu.be", "m.youtube.com", "music.youtube.com"),
    "tiktok": ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com"),
    "vimeo": ("vimeo.com",),
    "instagram": ("instagram.com", "instagram.com/reel", "instagram.com/tv"),
}


def detect_video_url(text: str) -> tuple[str, str] | None:
    """Detect the first supported video URL in free text.

    Returns (normalized_url, platform) or None if no supported video URL found.
    """
    if not text:
        return None

    # Find URL-like tokens.
    url_candidates = re.findall(r"https?://[^\s<>\"]+", text)
    for candidate in url_candidates:
        # Strip trailing punctuation that often follows URLs in text.
        candidate = candidate.rstrip(".,);!?]")
        safe = validate_video_url(candidate)
        if not safe:
            continue
        platform = _detect_platform(safe)
        if platform and platform != "unknown":
            return safe, platform
    return None


@dataclass
class VideoExtractionResult:
    """Outcome of a video extraction attempt."""

    success: bool
    platform: str | None = None
    external_id: str | None = None
    title: str | None = None
    duration_seconds: int | None = None
    thumbnail_url: str | None = None
    view_count: int | None = None
    uploader: str | None = None
    audio_url: str | None = None          # Direct audio stream URL (if extractable without download)
    # Enhanced metadata for better summarization
    description: str | None = None        # Video description
    tags: list[str] | None = None         # Video tags/hashtags
    comment_count: int | None = None      # Number of comments
    like_count: int | None = None         # Number of likes
    upload_date: str | None = None        # Upload date (YYYYMMDD)
    chapters: list[dict] | None = None    # Video chapters
    subtitles: dict | None = None         # Available subtitles/captions
    error_code: str | None = None          # one of ERROR_* constants
    error_message: str | None = None
    raw_info: dict[str, Any] | None = None


# Error codes
ERROR_UNSUPPORTED_PLATFORM = "unsupported_platform"
ERROR_INVALID_URL = "invalid_url"
ERROR_SSRF_BLOCKED = "ssrf_blocked"
ERROR_VIDEO_UNAVAILABLE = "video_unavailable"
ERROR_AUTH_REQUIRED = "auth_required"
ERROR_EXTRACTION_FAILURE = "extraction_failure"
ERROR_YTDLP_UPDATE_FAILURE = "ytdlp_update_failure"
ERROR_RESOURCE_LIMIT = "resource_limit_exceeded"
ERROR_TRANSIENT = "transient_error"


class VideoExtractionError(Exception):
    """Raised when video extraction fails with a classified error code."""

    def __init__(self, error_code: str, message: str):
        super().__init__(message)
        self.error_code = error_code
        self.message = message


def _is_private_hostname(hostname: str | None) -> bool:
    """Return True if the hostname resolves to a private/loopback/link-local address."""
    if not hostname:
        return True
    try:
        infos = socket.getaddrinfo(hostname, None)
    except (OSError, ValueError):
        # Cannot resolve — treat conservatively as unsafe.
        return True
    for _family, _type, _proto, _canon, sockaddr in infos:
        addr = sockaddr[0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified:
            return True
        for net in _PRIVATE_IP_NETWORKS:
            if ip in net:
                return True
    return False


def _looks_like_local_file(url: str) -> bool:
    """Reject file:// URLs and obvious local paths."""
    parsed = urlparse(url)
    return parsed.scheme.lower() not in _ALLOWED_SCHEMES or parsed.scheme.lower() == "file"


def validate_video_url(url: str) -> str | None:
    """Validate a video URL for safety.

    Returns the normalized URL if safe, or None if it should be rejected.
    Raises nothing — callers check the return value.
    """
    if not url or not url.strip():
        return None
    url = url.strip()

    try:
        parsed = urlparse(url)
    except ValueError:
        return None

    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        return None

    hostname = parsed.hostname
    if not hostname:
        return None

    # Reject localhost / private / internal destinations.
    if _is_private_hostname(hostname):
        return None

    # Reject credentials in URL (ssrf / info leak vector).
    if parsed.username or parsed.password:
        return None

    return url


def _is_outdated_extractor_error(message: str) -> bool:
    """Heuristic: does the error message suggest an outdated yt-dlp extractor?""|
    """
    for pat in _OUTDATED_EXTRACTOR_PATTERNS:
        if pat.search(message):
            return True
    return False


# ---------------------------------------------------------------------------
# yt-dlp auto-update with lock
# ---------------------------------------------------------------------------

_UPDATE_LOCK_FILE = Path(tempfile.gettempdir()) / "paios-ytdlp-update.lock"


def _run_ytdlp_update() -> tuple[bool, str | None, str | None]:
    """Run `yt-dlp -U` to update the extractor.

    Returns (success, old_version, new_version).
    Uses an fcntl file lock so concurrent workers never update simultaneously.
    """
    lock_fd = None
    try:
        lock_fd = open(_UPDATE_LOCK_FILE, "w")
        if HAS_FCNTL:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (OSError, BlockingIOError):
                # Another process is already updating — wait for it, then skip our own update.
                logger.info("yt-dlp update already in progress by another process; skipping")
                return False, None, None

        # Read old version before updating.
        old_version = _ytdlp_version()

        try:
            result = subprocess.run(
                [settings.YTDLP_PATH, "-U"],
                capture_output=True,
                text=True,
                timeout=120,
            )
        except FileNotFoundError:
            logger.error("yt-dlp executable not found at %r", settings.YTDLP_PATH)
            return False, old_version, None
        except subprocess.TimeoutExpired:
            logger.error("yt-dlp update timed out")
            return False, old_version, None

        new_version = _ytdlp_version()

        if result.returncode == 0:
            logger.info(
                "yt-dlp updated successfully: %s -> %s",
                old_version,
                new_version,
            )
            return True, old_version, new_version

        logger.warning(
            "yt-dlp update failed (rc=%s): %s",
            result.returncode,
            (result.stderr or result.stdout or "")[:500],
        )
        return False, old_version, new_version
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            lock_fd.close()


_last_update_attempt: float = 0.0


def _should_attempt_update() -> bool:
    """Respect the cooldown between yt-dlp auto-update attempts."""
    elapsed = time.monotonic() - _last_update_attempt
    return elapsed >= settings.YTDLP_UPDATE_LOCK_SECONDS


def _ytdlp_version() -> str | None:
    """Return the installed yt-dlp version, if available."""
    try:
        result = subprocess.run(
            [settings.YTDLP_PATH, "--version"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:  # noqa: BLE001
        pass
    return None


# ---------------------------------------------------------------------------
# yt-dlp options builder
# ---------------------------------------------------------------------------

def _build_ydl_opts(audio_only: bool = True, *, for_download: bool = False) -> dict[str, Any]:
    """Build yt-dlp options dict with SSRF-safe, resource-bounded settings.

    Args:
        audio_only: If True, configure for audio extraction.
        for_download: If True, include format selection for actual download.
                      If False (metadata extraction), skip format to avoid JS challenge issues.
    """
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": not for_download,  # Don't download for metadata extraction
        "writethumbnail": False,  # We handle thumbnails separately via metadata URL
        "concurrent_fragment_downloads": 3,
        "retries": 2,
        "fragment_retries": 2,
        "socket_timeout": 30,
    }
    # Only set audio extraction options for actual downloads
    if for_download:
        opts["extractaudio"] = audio_only
        if audio_only:
            opts["audioformat"] = "mp3"
            opts["audioquality"] = "5"
        # Flexible format selection for all platforms (especially YouTube Shorts)
        # Use yt-dlp's format sorting like the working downloader: bv*+ba/b with merge to mp4
        if audio_only:
            opts["format"] = "bestaudio[ext=m4a]/bestaudio/best"
        else:
            # Match working downloader: prefer h264 video up to 1080p + m4a audio, merge to mp4
            opts["format"] = "bv*+ba/b"
            opts["merge_output_format"] = "mp4"

    # JS runtime (deno) for YouTube challenge solving
    if settings.YTDLP_JS_RUNTIME:
        deno_path = Path(settings.YTDLP_JS_RUNTIME)
        if deno_path.is_file():
            opts["js_runtimes"] = {"deno": {"path": str(deno_path)}}
            logger.debug("JS runtime (deno) configured for yt-dlp: %s", deno_path)
        else:
            logger.warning("YTDLP_JS_RUNTIME configured but not found: %s", deno_path)

    # FFmpeg location for yt-dlp (required for merging formats)
    if settings.YTDLP_FFMPEG_LOCATION:
        ffmpeg_dir = Path(settings.YTDLP_FFMPEG_LOCATION)
        if ffmpeg_dir.is_dir():
            opts["ffmpeg_location"] = str(ffmpeg_dir)
            logger.debug("FFmpeg location configured for yt-dlp: %s", ffmpeg_dir)
        else:
            logger.warning("YTDLP_FFMPEG_LOCATION configured but not found: %s", ffmpeg_dir)

    # Cookie support — explicitly opt-in via config. Never expose cookie path in logs.
    if settings.YTDLP_COOKIES_ENABLED and settings.YTDLP_COOKIES_FILE:
        cookie_path = Path(settings.YTDLP_COOKIES_FILE)
        if cookie_path.is_file():
            # Restrict permissions: worker-only readable.
            try:
                current = cookie_path.stat().st_mode
                if current & (stat.S_IRGRP | stat.S_IROTH | stat.S_IWGRP | stat.S_IWOTH):
                    os.chmod(cookie_path, stat.S_IRUSR | stat.S_IWUSR)
                    logger.info("Restricted cookie file permissions to owner-only")
            except OSError:
                pass
            opts["cookiefile"] = str(cookie_path)
            logger.debug("Cookie file configured for yt-dlp extraction")
        else:
            logger.warning("YTDLP_COOKIES_FILE configured but not found: %s", cookie_path)

    # EJS (yt-dlp-ejs) for YouTube JavaScript challenge solving
    # This enables the embedded JavaScript solver for signature/n parameter challenges
    opts["extractor_args"] = {
        "youtube": {
            # Try multiple player clients for YouTube Shorts which are IP-restricted on Oracle Cloud
            # Order: web (default), mweb (mobile web), android, tv (TV app)
            "player_client": ["web", "mweb", "android", "tv"],
        },
        "youtube-ejs": {
            "dev": "false",  # Use built-in solver scripts, not development versions (string, not bool)
        },
    }

    return opts


def _classify_error(message: str) -> str:
    """Classify an extraction error message into an actionable error code."""
    lower = message.lower()

    if "unsupported url" in lower or "unsupported" in lower:
        return ERROR_UNSUPPORTED_PLATFORM
    if "invalid url" in lower or "malformed" in lower:
        return ERROR_INVALID_URL
    if "unavailable" in lower or "private video" in lower or "removed" in lower:
        return ERROR_VIDEO_UNAVAILABLE
    if "sign in" in lower or "login required" in lower or "auth" in lower:
        return ERROR_AUTH_REQUIRED
    if "403" in lower or "forbidden" in lower:
        return ERROR_AUTH_REQUIRED
    if "429" in lower or "rate limit" in lower or "too many requests" in lower:
        return ERROR_TRANSIENT
    if "network" in lower or "timeout" in lower or "connection" in lower:
        return ERROR_TRANSIENT
    if "extractor" in lower or "unable to extract" in lower:
        return ERROR_EXTRACTION_FAILURE
    return ERROR_EXTRACTION_FAILURE


# ---------------------------------------------------------------------------
# Public extraction entry point
# ---------------------------------------------------------------------------

async def extract_video_info(url: str) -> VideoExtractionResult:
    """Extract metadata for a supported video URL.

    Does NOT download the full video. Returns metadata (title, id, duration,
    thumbnail) and a direct audio URL where available.

    Raises VideoExtractionError with a classified error code on failure.
    """
    safe_url = validate_video_url(url)
    if not safe_url:
        raise VideoExtractionError(ERROR_SSRF_BLOCKED, f"Unsafe or unsupported video URL: {url[:120]}")

    # Try to identify platform early for unsupported-platform errors.
    platform = _detect_platform(safe_url)

    # For metadata extraction, don't set format - let yt-dlp pick automatically
    # Format selection requires available formats which need JS challenge solving
    opts = _build_ydl_opts(audio_only=True, for_download=False)
    try:
        import yt_dlp  # type: ignore
    except ImportError as exc:
        logger.error("yt-dlp is not installed: %s", exc)
        raise VideoExtractionError(
            ERROR_EXTRACTION_FAILURE,
            "yt-dlp is not installed on the server",
        )

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(safe_url, download=False)
    except Exception as exc:
        msg = str(exc)
        logger.warning("yt-dlp extraction failed for %s: %s", safe_url[:120], msg[:300])

        # If it looks like an outdated extractor, attempt one controlled update + retry.
        if _is_outdated_extractor_error(msg) and _should_attempt_update():
            global _last_update_attempt
            _last_update_attempt = time.monotonic()
            success, old_ver, new_ver = _run_ytdlp_update()
            if success:
                logger.info("Retrying extraction after yt-dlp update %s -> %s", old_ver, new_ver)
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        info = ydl.extract_info(safe_url, download=False)
                except Exception as exc2:
                    msg2 = str(exc2)
                    code = _classify_error(msg2)
                    logger.error("Retry after yt-dlp update failed: %s", msg2[:300])
                    raise VideoExtractionError(code, msg2)
            else:
                logger.warning("yt-dlp update attempted but did not succeed; preserving capture for retry")
                raise VideoExtractionError(ERROR_YTDLP_UPDATE_FAILURE, msg)

        code = _classify_error(msg)
        raise VideoExtractionError(code, msg)

    if not info:
        raise VideoExtractionError(ERROR_EXTRACTION_FAILURE, "yt-dlp returned no info")

    # Extract key fields.
    external_id = info.get("id") or info.get("video_id")
    title = info.get("title")
    duration = info.get("duration")
    thumbnail = info.get("thumbnail")
    view_count = info.get("view_count")
    uploader = info.get("uploader") or info.get("channel")

    # Enhanced metadata for better AI summarization
    description = info.get("description")
    tags = info.get("tags")  # List of tags/hashtags
    comment_count = info.get("comment_count")
    like_count = info.get("like_count")
    upload_date = info.get("upload_date")  # YYYYMMDD
    chapters = info.get("chapters")  # List of chapter dicts
    subtitles = info.get("subtitles") or info.get("automatic_captions")

    if not external_id or not title:
        raise VideoExtractionError(ERROR_EXTRACTION_FAILURE, "yt-dlp info missing id or title")

    # Determine direct audio URL if present (some extractors provide it).
    audio_url = None
    formats = info.get("formats") or []
    for fmt in formats:
        if fmt.get("acodec") and fmt.get("acodec") != "none" and not fmt.get("vcodec"):
            audio_url = fmt.get("url")
            break

    result = VideoExtractionResult(
        success=True,
        platform=platform,
        external_id=str(external_id),
        title=title,
        duration_seconds=int(duration) if duration else None,
        thumbnail_url=thumbnail,
        view_count=view_count,
        uploader=uploader,
        audio_url=audio_url,
        description=description,
        tags=tags,
        comment_count=comment_count,
        like_count=like_count,
        upload_date=upload_date,
        chapters=chapters,
        subtitles=subtitles,
        raw_info=info,
    )
    logger.info(
        "Video extracted: platform=%s id=%s title=%r duration=%ss tags=%d desc_len=%d",
        platform,
        external_id,
        title,
        duration,
        len(tags) if tags else 0,
        len(description) if description else 0,
    )
    return result


def _detect_platform(url: str) -> str | None:
    """Best-effort platform detection from URL hostname."""
    try:
        host = urlparse(url).hostname or ""
    except ValueError:
        return None
    host = host.lower()
    if "youtube.com" in host or "youtu.be" in host:
        return "youtube"
    if "tiktok.com" in host:
        return "tiktok"
    if "vimeo.com" in host:
        return "vimeo"
    if "instagram.com" in host:
        return "instagram"
    return "unknown"


_YOUTUBE_ID_RE = re.compile(
    r"(?:v=|youtu\.be/|embed/|shorts/)([0-9A-Za-z_-]{6,})"
)
_TIKTOK_ID_RE = re.compile(r"/video/(\d+)")


def _extract_platform_video_id(url: str, platform: str) -> str | None:
    """Extract platform-specific video id from a URL."""
    if platform == "youtube":
        m = _YOUTUBE_ID_RE.search(url)
        return m.group(1) if m else None
    if platform == "tiktok":
        m = _TIKTOK_ID_RE.search(url)
        return m.group(1) if m else None
    return None


async def download_audio(
    url: str,
    output_path: Path,
    *,
    platform: str | None = None,
) -> dict[str, Any]:
    """Download the video's own audio track to ``output_path`` (mp3).

    For TikTok, yt-dlp's standalone ``audio`` format is often the *original
    sound* (full music track, sometimes minutes long and without the video's
    voiceover) rather than the audio of the video itself. There we download
    the best mp4 (video + synced audio) and let FFmpegExtractAudio pull the
    audio out of it. Other platforms keep audio-only downloads.

    Returns a dict with file size and path. Raises VideoExtractionError on failure.
    """
    safe_url = validate_video_url(url)
    if not safe_url:
        raise VideoExtractionError(ERROR_SSRF_BLOCKED, f"Unsafe video URL: {safe_url[:120]}")

    import yt_dlp  # type: ignore

    opts = _build_ydl_opts(audio_only=True, for_download=True)
    opts["outtmpl"] = str(output_path) + ".%(ext)s"
    # TikTok needs special handling - use mp4 format
    if platform == "tiktok":
        opts["format"] = "best[ext=mp4][vcodec!=none][acodec!=none]/best[ext=mp4]/best"
    opts["postprocessors"] = [
        {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "64"},
    ]

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([safe_url])
    except Exception as exc:
        msg = str(exc)
        logger.warning("yt-dlp download failed for %s: %s", safe_url[:120], msg[:300])
        code = _classify_error(msg)
        raise VideoExtractionError(code, msg)

    # Find the downloaded file (yt-dlp may change extension after post-processing).
    downloaded = None
    for candidate in output_path.parent.iterdir():
        if candidate.name.startswith(output_path.name) and candidate != output_path:
            downloaded = candidate
            break
    if not downloaded:
        # Fallback: look for any file with the stem we asked for.
        stem = output_path.name
        for candidate in output_path.parent.glob(stem + ".*"):
            downloaded = candidate
            break

    if not downloaded or not downloaded.exists():
        raise VideoExtractionError(ERROR_EXTRACTION_FAILURE, "Downloaded audio file not found after yt-dlp run")

    size = downloaded.stat().st_size
    max_bytes = settings.VIDEO_MAX_DOWNLOAD_MB * 1024 * 1024
    if size > max_bytes:
        downloaded.unlink(missing_ok=True)
        raise VideoExtractionError(
            ERROR_RESOURCE_LIMIT,
            f"Downloaded audio {size / (1024*1024):.1f}MB exceeds limit {settings.VIDEO_MAX_DOWNLOAD_MB}MB",
        )

    logger.info("Downloaded audio: %s (%d bytes)", downloaded, size)
    return {"path": str(downloaded), "size": size}


async def download_video(
    url: str,
    output_path: Path,
    *,
    platform: str | None = None,
) -> dict[str, Any]:
    """Download the full video file (mp4) to ``output_path`` for frame extraction/OCR.

    Unlike download_audio, this keeps the video stream intact.
    Returns a dict with file size and path. Raises VideoExtractionError on failure.
    """
    safe_url = validate_video_url(url)
    if not safe_url:
        raise VideoExtractionError(ERROR_SSRF_BLOCKED, f"Unsafe video URL: {safe_url[:120]}")

    import yt_dlp  # type: ignore

    opts = _build_ydl_opts(audio_only=False, for_download=True)
    opts["outtmpl"] = str(output_path) + ".%(ext)s"
    # No audio extraction postprocessor
    opts["postprocessors"] = []

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([safe_url])
    except Exception as exc:
        msg = str(exc)
        logger.warning("yt-dlp video download failed for %s: %s", safe_url[:120], msg[:300])
        code = _classify_error(msg)
        raise VideoExtractionError(code, msg)

    # Find the downloaded file
    downloaded = None
    for candidate in output_path.parent.iterdir():
        if candidate.name.startswith(output_path.name) and candidate != output_path:
            downloaded = candidate
            break
    if not downloaded:
        stem = output_path.name
        for candidate in output_path.parent.glob(stem + ".*"):
            downloaded = candidate
            break

    if not downloaded or not downloaded.exists():
        raise VideoExtractionError(ERROR_EXTRACTION_FAILURE, "Downloaded video file not found after yt-dlp run")

    size = downloaded.stat().st_size
    max_bytes = settings.VIDEO_MAX_DOWNLOAD_MB * 1024 * 1024
    if size > max_bytes:
        downloaded.unlink(missing_ok=True)
        raise VideoExtractionError(
            ERROR_RESOURCE_LIMIT,
            f"Downloaded video {size / (1024*1024):.1f}MB exceeds limit {settings.VIDEO_MAX_DOWNLOAD_MB}MB",
        )

    logger.info("Downloaded video: %s (%d bytes)", downloaded, size)
    return {"path": str(downloaded), "size": size}
