"""Video enrichment: yt-dlp/ffmpeg in threads plus cloud audio/vision only.

No local ML models: transcription goes through ``AIRouter.audio`` and slide text
through ``AIRouter.vision``. Every blocking call is wrapped in ``asyncio.to_thread``.
"""

import asyncio
import contextlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from app.ai import AIConfigurationError, AIProviderError, AIRouter, ImageInput
from app.core.logging import mask_secrets
from app.core.net import SSRFError, async_validate_external_url, validate_external_url
from app.core.paths import (
    CapturePathError,
    async_ensure_capture_root,
    validate_capture_path,
    video_temp_root,
)
from app.services.video_platforms import video_platform_for_url

logger = logging.getLogger(__name__)

MAX_SLIDE_BYTES = 8 * 1024 * 1024
MAX_SLIDES = 10
MAX_COMMENTS = 20
MAX_AUDIO_BYTES = 25 * 1024 * 1024
# Hard cap enforced while yt-dlp downloads (max_filesize + progress hook),
# not merely after the file lands on disk; only the worst-quality stream
# variant is ever requested for the frame scan.
MAX_VIDEO_BYTES = 100 * 1024 * 1024
MAX_REDIRECTS = 5
IMAGE_EXTENSIONS = frozenset({"jpg", "jpeg", "png", "webp", "heic", "gif"})
IMAGE_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".gif": "image/gif",
}
# Whisper (Groq) accepts flac, mp3, mp4, mpeg, mpga, m4a, ogg, wav and webm.
# The MIME type MUST follow the real file extension: sending an m4a/webm
# container as ``audio/mpeg`` makes the API guess wrong and Whisper can
# answer with a garbage/hallucinated English loop.
AUDIO_MIME = {
    ".mp3": "audio/mpeg",
    ".mpga": "audio/mpeg",
    ".mpeg": "audio/mpeg",
    ".mp4": "audio/mp4",
    ".m4a": "audio/mp4",
    ".aac": "audio/mp4",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".webm": "audio/webm",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
}
DEFAULT_AUDIO_MIME = "audio/mpeg"
# YouTube oEmbed fallback (used only when yt-dlp metadata fails, e.g. the
# "Sign in to confirm you're not a bot" wall on Shorts): title/author only.
YOUTUBE_OEMBED_URL = "https://www.youtube.com/oembed"
YOUTUBE_OEMBED_TIMEOUT_SECONDS = 10
# A real speech clip is tens of KiB even at 128 kbps; anything below this is
# an empty/partial container (yt-dlp aborted, site returned a stub).
MIN_AUDIO_BYTES = 4 * 1024
# 16 kHz mono is exactly what Whisper expects; 128 kbps keeps the speech
# intelligible instead of the old aggressive 64 kbps compression.
AUDIO_POSTPROCESSOR_ARGS = ("-ar", "16000", "-ac", "1")
NOTHING_RECOGNIZED_TEXT = "Речь и текст на видео не распознаны"

# Muxed MP4 selectors (video and audio in one file) so ffmpeg can take the
# speech track that actually belongs to the picture. TikTok also exposes a
# separate ``format_id=audio`` stream whose duration can be unrelated to
# the clip (99s video vs 599s audio observed in prod), so TikTok audio must
# never be fetched as blind ``bestaudio``. The fallback chain stays the
# cheap ``worst`` muxed stream; the generic video download remains
# ``worst``-first because the optional frame scan only needs tiny frames.
VIDEO_FORMAT = "worst[ext=mp4][vcodec!=none][acodec!=none]/worst[ext=mp4]/worst/best"
TIKTOK_AUDIO_FORMAT = "best[ext=mp4][vcodec!=none][acodec!=none]/worst[ext=mp4]/worst/best"

# Whisper loop/hallucination heuristics (see ``is_whisper_hallucination``).
HALLUCINATION_MIN_WORDS = 6
HALLUCINATION_MAX_PHRASE = 4
HALLUCINATION_MIN_REPEATS = 3
HALLUCINATION_PHRASE_COVERAGE = 0.6
HALLUCINATION_UNIQUE_MIN_WORDS = 12
HALLUCINATION_UNIQUE_RATIO = 0.4

# Service meta tags the model invents when a section is empty
# ("#Thank you", "#повтор", "#нет слайдов", "#нет комментариев").
SERVICE_TAG_PARTS = (
    "thank you",
    "thanks",
    "спасибо",
    "нет слайд",
    "нет коммент",
    "нет текст",
    "нет речи",
    "не распознан",
    "транскрибац",
    "транскрипт",
    "transcri",
    "no slide",
    "no comment",
    "no text",
    "no speech",
    "repeat",
    "повтор",
    "субтит",
    "subtitle",
    "whisper",
    "asr",
)

SLIDE_PROMPT = (
    "Прочитай весь текст с этого изображения дословно, без выдуманных деталей. "
    "Если текста нет — ответь пустой строкой."
)
SUMMARY_PROMPT = (
    "Составь выжимку видео строго по фактам. Ответь только JSON с полями "
    "description (1 короткое предложение — суть видео), "
    "summary (2–4 коротких пункта списком строк; максимум по 1 короткому "
    "предложению в каждом пункте, без воды и повторов), "
    "tags (3-8 коротких тегов, это темы видео, а не названия полей).\n"
    "Опирайся только на заголовок, описание автора, транскрибацию, текст слайдов "
    "и комментарии ниже. Не придумывай факты.\n"
    "Запрещены служебные пометки о процессе — их нельзя писать ни в description, "
    "ни в summary, ни в tags: «нет слайдов», «нет комментариев», «транскрибация», "
    "«транскрипт», «повтор», «Thank you», «asr», «whisper», «шум», «не распознано». "
    "Пустые разделы просто не упоминай.\n"
    f"Если данных нет вообще (пустая транскрибация, нет слайдов и нет описания) — "
    f'верни description="{NOTHING_RECOGNIZED_TEXT}", '
    f'summary="{NOTHING_RECOGNIZED_TEXT}", tags=[].\n\n'
    "Заголовок: {title}\nОписание автора: {description}\n"
    "Транскрибация: {transcript}\nТекст слайдов: {slides}\nКомментарии: {comments}"
)


def _normalized_words(text: str) -> list[str]:
    """Lowercase word tokens without punctuation (Cyrillic and Latin alike)."""
    return [word for word in re.findall(r"[^\W_]+", text.lower()) if word]


def is_whisper_hallucination(text: str) -> bool:
    """Detect a Whisper loop/hallucination such as "so Thank you. so Thank you.".

    Pure and deliberately conservative: normal Russian or English speech must
    pass untouched. Only two signals are used:

    * a short phrase (1-4 words) is repeated 3+ times and covers most of the
      transcript — the classic "Thank you. Thank you. Thank you…" loop;
    * a long transcript has almost no unique words (garbage instead of speech).

    Short transcripts are never judged on repetition alone: a clip that really
    says "спасибо" or "thank you" once must not be thrown away.
    """
    words = _normalized_words(text or "")
    total = len(words)
    if total < HALLUCINATION_MIN_WORDS:
        return False
    for size in range(1, HALLUCINATION_MAX_PHRASE + 1):
        phrases = Counter(tuple(words[index : index + size]) for index in range(total - size + 1))
        repeats = max(phrases.values(), default=0)
        if (
            repeats >= HALLUCINATION_MIN_REPEATS
            and repeats * size / total >= HALLUCINATION_PHRASE_COVERAGE
        ):
            return True
    distinct = len(set(words))
    return (
        total >= HALLUCINATION_UNIQUE_MIN_WORDS
        and distinct / total <= HALLUCINATION_UNIQUE_RATIO
    )


def audio_mime_type(value: str | Path) -> str:
    """MIME type from the real file extension, never a blind ``audio/mpeg``."""
    return AUDIO_MIME.get(Path(str(value)).suffix.lower(), DEFAULT_AUDIO_MIME)


def _float_or_none(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if number > 0 else None


def _duration_text(value: float | None) -> str:
    return f"{value:.1f}s" if isinstance(value, int | float) else "unknown"


def _probe_audio(path: Path) -> tuple[float | None, bool | None]:
    """``(duration_seconds, has_audio_stream)`` from ffprobe (blocking).

    ``(None, None)`` means "unknown" — ffprobe is missing, the file cannot be
    decoded or the output is unusable. Only a successful probe with at least
    one stream may report that the container really has no audio track, so a
    broken probe can never discard a good download.
    """
    try:
        completed = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,duration",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            check=False,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None
    if completed.returncode != 0:
        return None, None
    try:
        payload = json.loads(completed.stdout or b"{}")
    except (json.JSONDecodeError, TypeError, ValueError):
        return None, None
    if not isinstance(payload, dict):
        return None, None
    streams = [item for item in payload.get("streams") or [] if isinstance(item, dict)]
    if not streams:
        return None, None
    has_audio = any(item.get("codec_type") == "audio" for item in streams)
    container = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    duration = _float_or_none(container.get("duration"))
    if duration is None:
        duration = next(
            (
                value
                for value in (_float_or_none(item.get("duration")) for item in streams)
                if value is not None
            ),
            None,
        )
    return duration, has_audio


def _audio_stats(path: Path) -> tuple[int, float | None, bool | None]:
    """``(bytes, duration_seconds, has_audio_stream)`` for a downloaded file."""
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    duration, has_audio = _probe_audio(path)
    return size, duration, has_audio


def _probe_audio_format(path: Path) -> tuple[int | None, int | None]:
    """``(sample_rate, channels)`` of the first audio stream, or unknowns.

    Separate from :func:`_probe_audio` (whose two-tuple shape is part of the
    existing pipeline contract): ``(None, None)`` means ffprobe is missing or
    could not read the file, never a claim about the real stream.
    """
    try:
        completed = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=sample_rate,channels",
                "-of",
                "json",
                str(path),
            ],
            check=False,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, None
    if completed.returncode != 0:
        return None, None
    try:
        payload = json.loads(completed.stdout or b"{}")
    except (json.JSONDecodeError, TypeError, ValueError):
        return None, None
    if not isinstance(payload, dict):
        return None, None
    streams = [item for item in payload.get("streams") or [] if isinstance(item, dict)]
    if not streams:
        return None, None
    stream = streams[0]

    def _int_or_none(value: object) -> int | None:
        if isinstance(value, bool):
            return None
        try:
            number = int(str(value))  # ffprobe reports these as JSON strings.
        except (TypeError, ValueError):
            return None
        return number if number > 0 else None

    return _int_or_none(stream.get("sample_rate")), _int_or_none(stream.get("channels"))


def _is_duration_mismatch(audio_duration: float | None, expected_duration: float | None) -> bool:
    """True when a downloaded track cannot belong to the expected clip.

    Deliberately one-sided thresholds (``audio > expected * 1.25 + 5`` or
    ``audio < expected * 0.5 - 5``): small container/edit differences stay
    untouched, while the prod TikTok case (599s audio for a 99s clip) is
    caught immediately. Unknown durations never trigger a mismatch.
    """
    if audio_duration is None or expected_duration is None:
        return False
    return (
        audio_duration > expected_duration * 1.25 + 5
        or audio_duration < expected_duration * 0.5 - 5
    )


def _normalize_audio(path: Path, workdir: Path) -> Path:
    """Return a 16 kHz mono MP3 for Whisper, converting with ffmpeg if needed.

    ``FFmpegExtractAudio`` postprocessor args are skipped by yt-dlp when the
    downloaded file already is an ``.mp3``, so the 16 kHz/mono guarantee
    cannot rely on it alone: an already-mp3 file at the wrong sample rate
    or channel count is converted here explicitly. When ffprobe proves the
    file already is 16000 Hz / 1 channel it is kept as-is (no wasted CPU on
    the small prod VM); when the probe is unknown the conversion is still
    attempted. The output always stays inside ``workdir`` and must fit
    ``MAX_AUDIO_BYTES``; on any ffmpeg failure the original file is kept so
    a broken probe/ffmpeg can never discard a good download.
    """
    source = Path(path)
    try:
        if source.stat().st_size == 0:
            return source
    except OSError:
        return source
    try:
        sample_rate, channels = _probe_audio_format(source)
    except Exception:
        sample_rate, channels = None, None
    if sample_rate == 16000 and channels == 1:
        return source
    target = Path(workdir) / "normalized.mp3"
    try:
        if source.resolve() == target.resolve():
            target = Path(workdir) / "normalized-16k.mp3"
    except OSError:
        pass
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-vn",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-b:a",
                "128k",
                str(target),
            ],
            check=True,
            capture_output=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        with contextlib.suppress(OSError):
            target.unlink(missing_ok=True)
        return source
    try:
        size = target.stat().st_size
    except OSError:
        return source
    if size == 0 or size > MAX_AUDIO_BYTES:
        with contextlib.suppress(OSError):
            target.unlink(missing_ok=True)
        return source
    return target


# Descriptive alias: this is the Whisper-input normalization step.
_normalize_audio_for_whisper = _normalize_audio


def _extract_audio_ffmpeg(video_path: Path, workdir: Path) -> Path | None:
    """Recover the audio track from a downloaded video with ffmpeg (blocking)."""
    target = Path(workdir) / "recovered.mp3"
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(video_path),
                "-vn",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-b:a",
                "128k",
                str(target),
            ],
            check=True,
            capture_output=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return target if target.is_file() and target.stat().st_size > 0 else None


class VideoEnrichmentError(RuntimeError):
    """Video metadata or download failed; the card is saved with the source URL."""


class VideoDownloader(Protocol):
    def metadata(self, url: str) -> dict: ...

    def comments(self, url: str, limit: int) -> list[dict]: ...

    def download_audio(self, url: str, workdir: Path) -> Path | None: ...

    def download_video(self, url: str, workdir: Path) -> Path | None: ...


def _plain(value: object) -> object:
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


def platform_for(url: str) -> str | None:
    """Supported-platform label for a URL (shared whitelist; see video_platforms)."""
    return video_platform_for_url(url)


def ensure_supported_video_platform(url: str) -> str:
    """Return the whitelisted platform name or raise ``VideoEnrichmentError``.

    Fail-closed gate shared by the pipeline, the capture processor and
    the yt-dlp downloader: a legacy or hand-crafted capture whose URL is
    not on the platform whitelist (e.g. queued before intake validation
    existed) must never reach yt-dlp or any other network download.
    """
    platform = video_platform_for_url(url)
    if platform is None:
        raise VideoEnrichmentError("Unsupported video platform")
    return platform


def _image_urls(info: dict) -> list[str]:
    entries = info.get("entries") or []
    urls: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        extension = str(entry.get("ext") or "").lower().lstrip(".")
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
            continue
        suffix = Path(urlsplit(url).path).suffix.lstrip(".").lower()
        if extension in IMAGE_EXTENSIONS or suffix in IMAGE_EXTENSIONS:
            urls.append(url)
    return urls[:MAX_SLIDES]


def is_slideshow(info: dict) -> bool:
    return bool(_image_urls(info))


def _scrub_cookie_path(message: str, cookies_file: object = "") -> str:
    """Remove the yt-dlp cookies file path from any stored/logged message."""
    path = str(cookies_file or "").strip()
    if path:
        message = message.replace(path, "[cookies file]")
    return message


def _error(
    errors: dict, step: str, exc: BaseException, *, cookies_file: object = ""
) -> None:
    errors[step] = {
        "type": type(exc).__name__,
        "message": _scrub_cookie_path(mask_secrets(str(exc)), cookies_file)[:500],
    }
    logger.warning("Video enrichment step failed: %s (%s)", step, type(exc).__name__)


def _size_limit_hook(limit_bytes: int):
    """yt-dlp progress hook that aborts the download once a cap is exceeded.

    ``max_filesize`` alone is bypassable when a site does not report the
    final size up front (unknown / estimated totals, chunked transfers),
    so the downloaded byte counter is checked on every progress event.
    Raising inside the hook aborts the download; the partial file stays in
    the pipeline temp dir and is removed by the pipeline cleanup.
    """

    def hook(status: dict) -> None:
        if status.get("status") != "downloading":
            return
        downloaded = status.get("downloaded_bytes") or 0
        total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
        if downloaded > limit_bytes or total > limit_bytes:
            raise VideoEnrichmentError("Downloaded file is too large")

    return hook


class YtDlpDownloader:
    """Blocking yt-dlp adapter. Only call it through ``asyncio.to_thread``."""

    def __init__(
        self,
        *,
        ffmpeg_location: str | None = None,
        cookies_file: str | Path | None = None,
        ytdlp_cookies_file: str | Path | None = None,
    ) -> None:
        self.ffmpeg_location = ffmpeg_location
        # Server-side Netscape cookies.txt for YouTube (bot-check wall).
        # Only its existence is ever checked here; the path/content are
        # never logged and never written into metadata or errors.
        # ``ytdlp_cookies_file`` is accepted as an alias for ``cookies_file``.
        resolved = str(cookies_file or ytdlp_cookies_file or "")
        self.cookies_file = resolved
        self.ytdlp_cookies_file = resolved

    def _cookies_path(self) -> str:
        """Configured cookiefile path, or "" when unset/missing/unusable."""
        path = (self.cookies_file or getattr(self, "ytdlp_cookies_file", "")).strip()
        if not path:
            return ""
        try:
            return path if Path(path).is_file() else ""
        except (OSError, ValueError):
            return ""

    def _opts(self, **extra: object) -> dict:
        options: dict = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "socket_timeout": 20,
            "retries": 1,
            # Metadata/comments describe one video only: never expand a
            # playlist URL into its whole list.
            "noplaylist": True,
        }
        if self.ffmpeg_location:
            options["ffmpeg_location"] = self.ffmpeg_location
        cookies = self._cookies_path()
        if cookies:
            options["cookiefile"] = cookies
        options.update(extra)
        # A caller must never override the scrubbed cookiefile choice.
        if cookies:
            options["cookiefile"] = cookies
        else:
            options.pop("cookiefile", None)
        return options

    def _load(self):
        try:
            import yt_dlp
        except ImportError as exc:  # pragma: no cover - depends on the deployment image
            raise VideoEnrichmentError("yt-dlp is not installed") from exc
        return yt_dlp

    def metadata(self, url: str) -> dict:
        # Re-validate here (not only in the pipeline) so the downloader is
        # safe when used standalone: SSRF check for direct private-IP
        # URLs plus the platform whitelist gate. Redirects *inside*
        # yt-dlp to private addresses still cannot be re-validated per
        # hop in-process and need an egress firewall (Stage 9 infra —
        # SSRF is therefore NOT fully solved by these checks alone).
        validate_external_url(url)
        ensure_supported_video_platform(url)
        yt_dlp = self._load()
        with yt_dlp.YoutubeDL(self._opts(skip_download=True)) as ydl:
            info = ydl.extract_info(url, download=False)
        return _plain(info) if isinstance(info, dict) else {}

    def comments(self, url: str, limit: int = MAX_COMMENTS) -> list[dict]:
        validate_external_url(url)
        ensure_supported_video_platform(url)
        yt_dlp = self._load()
        with yt_dlp.YoutubeDL(self._opts(skip_download=True, getcomments=True)) as ydl:
            info = ydl.extract_info(url, download=False)
        comments = info.get("comments") if isinstance(info, dict) else None
        if not isinstance(comments, list):
            return []
        result: list[dict] = []
        for comment in comments[:limit]:
            if not isinstance(comment, dict):
                continue
            text = comment.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            result.append(
                {
                    "author": str(comment.get("author") or "")[:120],
                    "text": text.strip()[:500],
                    "like_count": comment.get("like_count")
                    if isinstance(comment.get("like_count"), int)
                    else None,
                }
            )
        return result

    def _download(self, url: str, workdir: Path, *, kind: str) -> Path | None:
        validate_external_url(url)
        platform = ensure_supported_video_platform(url)
        yt_dlp = self._load()
        template = str(Path(workdir) / f"{kind}.%(ext)s")
        # TikTok audio comes from a muxed video file, so the temporary
        # download is capped by the video limit; the extracted MP3 itself
        # is still bounded by MAX_AUDIO_BYTES downstream.
        is_tiktok_audio = kind == "audio" and platform == "tiktok"
        limit = MAX_VIDEO_BYTES if kind != "audio" or is_tiktok_audio else MAX_AUDIO_BYTES
        options = self._opts(
            outtmpl=template,
            noplaylist=True,
            max_filesize=limit,
            progress_hooks=[_size_limit_hook(limit)],
        )
        if kind == "audio":
            # TikTok: never the separate ``format_id=audio`` bestaudio
            # stream (its duration may not match the clip at all) — take a
            # muxed MP4 and let the postprocessor extract its audio track.
            options["format"] = TIKTOK_AUDIO_FORMAT if is_tiktok_audio else "bestaudio/best"
            options["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    # 128 kbps instead of the old 64: speech stays intelligible.
                    "preferredquality": "128",
                }
            ]
            # 16 kHz mono — the native Whisper input; no extra compression.
            # (Pipeline still re-checks/normalizes after the download,
            # because yt-dlp skips this when the file already is .mp3.)
            options["postprocessor_args"] = list(AUDIO_POSTPROCESSOR_ARGS)
        else:
            options["format"] = VIDEO_FORMAT
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.extract_info(url, download=True)
        files = sorted(
            path
            for path in Path(workdir).glob(f"{kind}.*")
            if path.is_file() and not path.name.endswith(".part")
        )
        return files[0] if files else None

    def download_audio(self, url: str, workdir: Path) -> Path | None:
        return self._download(url, workdir, kind="audio")

    def download_video(self, url: str, workdir: Path) -> Path | None:
        return self._download(url, workdir, kind="video")


async def fetch_limited(
    url: str,
    *,
    max_bytes: int,
    client: httpx.AsyncClient | None = None,
) -> bytes:
    """Download with manual redirects, SSRF re-validation and a hard size limit."""
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=20)
    try:
        current = await async_validate_external_url(url)
        for _ in range(MAX_REDIRECTS + 1):
            async with client.stream(
                "GET", current, follow_redirects=False, headers={"Accept": "image/*,*/*"}
            ) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise VideoEnrichmentError("Redirect without a location")
                    current = await async_validate_external_url(urljoin(current, location))
                    continue
                if response.status_code >= 400:
                    raise VideoEnrichmentError(f"Download failed with HTTP {response.status_code}")
                chunks: list[bytes] = []
                total = 0
                async for part in response.aiter_bytes():
                    total += len(part)
                    if total > max_bytes:
                        raise VideoEnrichmentError("Downloaded file is too large")
                    chunks.append(part)
                return b"".join(chunks)
        raise VideoEnrichmentError("Too many redirects")
    finally:
        if owns_client:
            await client.aclose()


def _extract_frames(video_path: Path, workdir: Path, limit: int = 30) -> list[Path]:
    """Extract one frame per second with ffmpeg (blocking; call via to_thread)."""
    target = Path(workdir) / "frame-%03d.jpg"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(video_path),
            "-vf",
            "fps=1",
            "-frames:v",
            str(limit),
            str(target),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    return sorted(Path(workdir).glob("frame-*.jpg"))


def _json_object(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        value = json.loads(cleaned[start : end + 1])
    except (json.JSONDecodeError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _is_url_only(value: object) -> bool:
    """True when the whole value is just one bare http(s) URL, nothing else."""
    text = _text(value)
    return bool(text) and re.fullmatch(r"https?://\S+", text, flags=re.IGNORECASE) is not None


def _strip_bare_url(value: object, url: str | None = None) -> str:
    """Text without a bare URL: drop the exact ``url`` and URL-only lines.

    A user note written next to the link («ссылка + мой комментарий») keeps
    the note; a value consisting of the URL alone becomes empty. Internal
    whitespace of each kept line is collapsed so removing an inline URL
    cannot leave dangling double spaces.
    """
    text = _text(value)
    if not text:
        return ""
    if url:
        text = text.replace(url, " ")
    lines: list[str] = []
    for line in text.splitlines():
        cleaned = " ".join(line.split())
        if not cleaned or _is_url_only(cleaned):
            continue
        lines.append(cleaned)
    return "\n".join(lines).strip()


def _summary_text(value: object) -> str:
    """Compact summary from a string or a list of strings.

    ``list[str]`` points become at most four ``• …`` lines (empty and
    URL-only items are skipped) — the model often answers with a JSON
    array, and dropping it used to fall back to the raw description/URL.
    A plain one-line string is returned as-is; a URL-only string is never
    used as a summary.
    """
    items: list[object]
    if isinstance(value, list | tuple):
        items = list(value)
    elif isinstance(value, str) and "\n" in value.strip():
        items = list(value.strip().splitlines())
    elif isinstance(value, str):
        text = value.strip()
        return "" if _is_url_only(text) else text
    else:
        return ""
    points: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        cleaned = " ".join(item.split())
        cleaned = re.sub(r"^(?:[•*\-–—·]|\d+[.)])\s*", "", cleaned).strip()
        if not cleaned or _is_url_only(cleaned):
            continue
        points.append(cleaned)
        if len(points) >= 4:
            break
    return "\n".join(f"• {point}" for point in points)


_GENERIC_VIDEO_TITLE_PATTERNS = (
    re.compile(
        r"(?:tiktok|instagram|youtube|facebook)"
        r"(?:\s+(?:video|post|reel|short|clip|photo|image)s?)?"
        r"\s*(?:#\s*)?\d[\d_\-]*\s*\.?",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:tiktok|instagram|youtube|facebook)\s+(?:video|post|reel|short|clip|photo|image)s?",
        re.IGNORECASE,
    ),
    re.compile(r"(?:video|post|reel|short|clip)\s*#\s*\d[\d_\-]*\s*\.?", re.IGNORECASE),
    # Instagram service titles such as "Video by dimbogdano" / "Reel by
    # @some.user": the whole title is just "<kind> by <username>", so it
    # carries no real headline. A username is one token (@, dots,
    # underscores and hyphens allowed); real titles with ordinary words
    # after the username ("Video by the river at sunset") never fullmatch.
    re.compile(
        r"(?:video|reel|post|clip)\s+by\s+@?[A-Za-z0-9][A-Za-z0-9._\-]*",
        re.IGNORECASE,
    ),
    re.compile(r"#\d[\d_\-]*"),
    # The pipeline's own placeholder when yt-dlp returns no title at all.
    re.compile(r"(?:видео|video|ролик)", re.IGNORECASE),
)


def _is_generic_video_title(value: object) -> bool:
    """True for empty/URL-only titles and yt-dlp service templates.

    Covers the prod case ``TikTok video #7723288837308370215`` and similar
    ``Instagram video/post …`` stubs, while real titles that merely mention
    a platform (with actual words after it) stay untouched.
    """
    text = _text(value)
    if not text or _is_url_only(text):
        return True
    return any(pattern.fullmatch(text) for pattern in _GENERIC_VIDEO_TITLE_PATTERNS)


def _truncate_video_title(value: object, limit: int = 120) -> str:
    """Short caption trimmed to ``limit`` chars at a sentence/word boundary."""
    text = " ".join(_text(value).split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sentence_end = max(
        (match.end() for match in re.finditer(r"[.!?…](?=\s|$)", cut)),
        default=0,
    )
    if sentence_end >= 40:
        return cut[:sentence_end].strip()
    word_cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:—-–")
    if not word_cut:
        return text[: limit - 1].rstrip() + "…"
    return word_cut + "…"


def is_service_tag(tag: str) -> bool:
    """True for meta tags about the pipeline itself ("нет слайдов", "Thank you")."""
    normalized = " ".join(_normalized_words(tag))
    if not normalized:
        return True
    return any(part in normalized for part in SERVICE_TAG_PARTS)


def _tags(value: object) -> list[str]:
    """Clean card tags: no service meta tags, no duplicates, max 8."""
    if not isinstance(value, list):
        return []
    tags: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            continue
        tag = item.strip().lstrip("#").strip()
        if not tag or is_service_tag(tag):
            continue
        key = tag.casefold()
        if key in seen:
            continue
        seen.add(key)
        tags.append(tag[:40])
    return tags[:8]


@dataclass
class VideoEnrichment:
    title: str = ""
    description: str = ""
    summary: str = ""
    tags: list[str] = field(default_factory=list)
    transcript: str = ""
    slide_texts: list[str] = field(default_factory=list)
    comments: list[dict] = field(default_factory=list)
    comments_status: str = "skipped"
    status: str = "done"
    metadata: dict = field(default_factory=dict)
    errors: dict = field(default_factory=dict)


@dataclass
class TranscriptionResult:
    """Whisper outcome plus the diagnostics that go into the card metadata."""

    text: str = ""
    language: str | None = None
    duration_seconds: float | None = None
    attempts: int = 0
    status: str = "skipped"
    warning: str | None = None


class VideoPipeline:
    """Download, transcribe and summarize one video; always cleans the temp dir."""

    def __init__(
        self,
        router: AIRouter | None = None,
        *,
        downloader: VideoDownloader | None = None,
        temp_dir: str | Path | None = None,
        http_client: httpx.AsyncClient | None = None,
        frame_scan_enabled: bool = False,
        comments_enabled: bool | None = None,
        video_comments_enabled: bool | None = None,
        ytdlp_cookies_file: str | Path | None = None,
        cookies_file: str | Path | None = None,
        max_slide_bytes: int = MAX_SLIDE_BYTES,
    ) -> None:
        self.router = router
        # ``video_comments_enabled`` is an alias for ``comments_enabled``;
        # both default to off (see VIDEO_COMMENTS_ENABLED=false).
        if video_comments_enabled is not None:
            resolved_comments = video_comments_enabled
        elif comments_enabled is not None:
            resolved_comments = comments_enabled
        else:
            resolved_comments = False
        self.comments_enabled = bool(resolved_comments)
        self.video_comments_enabled = self.comments_enabled
        self.ytdlp_cookies_file = str(ytdlp_cookies_file or cookies_file or "")
        self.cookies_file = self.ytdlp_cookies_file
        self.downloader = downloader or YtDlpDownloader(
            cookies_file=self.ytdlp_cookies_file or None
        )
        self.temp_dir = Path(temp_dir) if temp_dir else None
        self.http_client = http_client
        self.frame_scan_enabled = frame_scan_enabled
        self.max_slide_bytes = max_slide_bytes

    def _cookie_path_for_scrub(self) -> str:
        """Cookies path to scrub from errors (explicit, else downloader's)."""
        if self.ytdlp_cookies_file:
            return self.ytdlp_cookies_file
        for attr in ("cookies_file", "ytdlp_cookies_file"):
            value = str(getattr(self.downloader, attr, "") or "")
            if value:
                return value
        return ""

    def _record_error(self, errors: dict, step: str, exc: BaseException) -> None:
        _error(errors, step, exc, cookies_file=self._cookie_path_for_scrub())

    async def _workdir(self) -> Path:
        root = self.temp_dir or video_temp_root()
        root = await async_ensure_capture_root(root)
        return await asyncio.to_thread(tempfile.mkdtemp, prefix="video-", dir=root)

    async def _cleanup(self, workdir: Path) -> None:
        try:
            safe = validate_capture_path(workdir)
        except CapturePathError as exc:
            logger.warning("Skipped video temp cleanup: %s", mask_secrets(str(exc)))
            return
        await asyncio.to_thread(shutil.rmtree, safe, True)

    async def _prepare_audio(
        self,
        url: str,
        workdir: Path,
        errors: dict,
        details: dict,
        expected_duration: float | int | str | None = None,
    ) -> Path | None:
        """Download the audio track, normalize it and recover it if it is wrong.

        ``details`` is filled with safe diagnostics only (extension, MIME,
        size, duration, source) — never the URL, query string or tokens.
        ``expected_duration`` is the clip duration from yt-dlp metadata: a
        downloaded track whose duration strongly diverges from it almost
        certainly belongs to another stream (the TikTok ``format_id=audio``
        bug: a 99s clip with 599s of audio), so the speech is re-extracted
        from a downloaded muxed video instead. Every accepted file is run
        through :func:`_normalize_audio` so Whisper always receives
        16 kHz mono, even when yt-dlp skipped its postprocessor because the
        download already was an ``.mp3``.
        """
        expected = _float_or_none(expected_duration)
        if expected is not None:
            details["video_duration_seconds"] = expected

        async def _normalize(path: Path) -> Path:
            try:
                return Path(await asyncio.to_thread(_normalize_audio, path, workdir))
            except Exception:
                logger.warning("Audio normalization failed; keeping the downloaded file")
                return Path(path)

        async def _finish_recovered(candidate: Path) -> Path:
            normalized = await _normalize(Path(candidate))
            nsize, nduration, _has_audio = await asyncio.to_thread(_audio_stats, normalized)
            details.update(
                {
                    "status": "recovered",
                    "source": "ffmpeg-video",
                    "extension": normalized.suffix.lower(),
                    "mime_type": audio_mime_type(normalized),
                    "bytes": nsize,
                    "duration_seconds": nduration,
                }
            )
            logger.info(
                "Audio recovered from video: ext=%s mime=%s bytes=%d duration=%s",
                details["extension"],
                details["mime_type"],
                nsize,
                _duration_text(nduration),
            )
            return normalized

        async def _finish_downloaded(downloaded: Path) -> Path:
            normalized = await _normalize(Path(downloaded))
            nsize, nduration, _has_audio = await asyncio.to_thread(_audio_stats, normalized)
            details.update(
                {
                    "status": "ok",
                    "source": "yt-dlp",
                    "extension": normalized.suffix.lower(),
                    "mime_type": audio_mime_type(normalized),
                    "bytes": nsize,
                    "duration_seconds": nduration,
                }
            )
            logger.info(
                "Audio downloaded: ext=%s mime=%s bytes=%d duration=%s",
                details["extension"] or "unknown",
                details["mime_type"],
                nsize,
                _duration_text(nduration),
            )
            return normalized

        recovered: Path | None = None
        recovery_attempted = False

        async def _try_recover() -> Path | None:
            # One recovery attempt per call at most: a failed TikTok muxed
            # download must not be re-downloaded again by the fallbacks below.
            nonlocal recovered, recovery_attempted
            if not recovery_attempted:
                recovery_attempted = True
                recovered = await self._recover_audio(url, workdir, errors)
            return recovered

        # TikTok: never trust the separate bestaudio stream (see
        # TIKTOK_AUDIO_FORMAT) — take a muxed video first and extract its
        # own audio track with ffmpeg. Fall back to the plain audio
        # download only when no usable recovered track exists.
        if platform_for(url) == "tiktok":
            candidate = await _try_recover()
            if candidate is not None:
                size, _candidate_duration, _candidate_has_audio = await asyncio.to_thread(
                    _audio_stats, candidate
                )
                if size >= MIN_AUDIO_BYTES:
                    details["reason"] = "tiktok_video_audio"
                    details["recovery_reason"] = "tiktok_video_audio"
                    return await _finish_recovered(candidate)
            logger.warning(
                "TikTok muxed-video audio unavailable; falling back to audio download"
            )

        try:
            audio_path = await asyncio.to_thread(self.downloader.download_audio, url, workdir)
        except Exception as exc:
            self._record_error(errors, "audio_download", exc)
            details["status"] = "download_failed"
            return None
        if audio_path is None:
            details["status"] = "unavailable"
            return None
        path = Path(audio_path)
        size, duration, has_audio = await asyncio.to_thread(_audio_stats, path)
        usable = size >= MIN_AUDIO_BYTES and has_audio is not False
        mismatch = _is_duration_mismatch(duration, expected)
        if usable and not mismatch:
            return await _finish_downloaded(path)

        if mismatch:
            details["reason"] = "duration_mismatch"
            details["recovery_reason"] = "duration_mismatch"
            logger.warning(
                "Audio duration mismatch (expected=%s, audio=%s, "
                "reason=duration_mismatch): extracting audio from the video with ffmpeg",
                _duration_text(expected),
                _duration_text(duration),
            )
            candidate = await _try_recover()
            if candidate is not None and expected is not None and duration is not None:
                rsize, rduration, _candidate_has_audio = await asyncio.to_thread(
                    _audio_stats, candidate
                )
                closer = (
                    rduration is not None
                    and abs(rduration - expected) < abs(duration - expected)
                )
                if rsize >= MIN_AUDIO_BYTES and closer:
                    return await _finish_recovered(candidate)
                logger.warning(
                    "Recovered audio does not match the video duration better "
                    "than the downloaded audio"
                )
            if usable:
                return await _finish_downloaded(path)

        # Empty/unreadable download (or a mismatch whose original is itself
        # unusable): recover from the video, reusing any earlier candidate
        # instead of downloading the video a second time.
        if not mismatch:
            logger.warning(
                "Downloaded audio looks empty or unreadable (bytes=%d, audio_stream=%s): "
                "extracting audio from the video with ffmpeg",
                size,
                has_audio,
            )
        candidate = await _try_recover()
        if candidate is None:
            details.update(
                {
                    "status": "empty",
                    "source": "yt-dlp",
                    "extension": path.suffix.lower(),
                    "mime_type": audio_mime_type(path),
                    "bytes": size,
                    "duration_seconds": duration,
                }
            )
            return None
        if not mismatch:
            details["reason"] = "empty_audio"
            details["recovery_reason"] = "empty_audio"
        return await _finish_recovered(candidate)

    async def _recover_audio(self, url: str, workdir: Path, errors: dict) -> Path | None:
        try:
            video = await asyncio.to_thread(self.downloader.download_video, url, workdir)
        except Exception as exc:
            self._record_error(errors, "audio_recovery", exc)
            return None
        if video is None:
            logger.warning("Audio recovery skipped: no video file to extract from")
            return None
        recovered = await asyncio.to_thread(_extract_audio_ffmpeg, Path(video), workdir)
        if recovered is None:
            logger.warning("Audio recovery failed: ffmpeg is unavailable or the track is silent")
        return recovered

    async def _whisper_request(
        self,
        data: bytes,
        filename: str,
        mime: str,
        errors: dict,
        step: str,
        *,
        language: str | None = None,
    ) -> tuple[str, dict]:
        """One Whisper call; returns the text plus language/duration diagnostics."""
        try:
            response = await self.router.audio(
                data,
                audio_filename=filename,
                audio_mime_type=mime,
                audio_language=language,
            )
        except (AIConfigurationError, AIProviderError) as exc:
            self._record_error(errors, step, exc)
            return "", {}
        text = response.text.strip()
        info = {
            "language": getattr(response, "language", None),
            "duration": getattr(response, "duration", None),
        }
        logger.info(
            "Whisper response: requested_language=%s detected_language=%s duration=%s words=%d",
            language or "auto",
            info["language"] or "unknown",
            _duration_text(info["duration"]),
            len(_normalized_words(text)),
        )
        return text, info

    async def _transcribe(self, audio_path: Path, errors: dict) -> TranscriptionResult:
        """Transcribe deterministically; retry once with ``language="ru"`` on a loop.

        Auto-detection is kept as the default. If the text looks like a Whisper
        hallucination (a repeated short phrase, no unique words), the exact
        same audio is sent again with ``language="ru"`` because the real-world
        failure was Russian speech "detected" as a looping English "Thank you".
        A successful retry wins; if both attempts are garbage the transcript is
        cleared and a soft warning is stored instead of failing the card.
        """
        if self.router is None:
            errors["audio"] = {"type": "AIConfigurationError", "message": "AI router is not set"}
            return TranscriptionResult()
        if not audio_path.is_file():
            return TranscriptionResult()
        size = await asyncio.to_thread(lambda: audio_path.stat().st_size)
        if size > MAX_AUDIO_BYTES:
            errors["audio"] = {"type": "VideoEnrichmentError", "message": "Audio is too large"}
            return TranscriptionResult()
        if not size:
            return TranscriptionResult(status="empty", warning="Аудиофайл пустой")
        data = await asyncio.to_thread(audio_path.read_bytes)
        mime = audio_mime_type(audio_path)
        filename = f"audio{audio_path.suffix.lower() or '.mp3'}"
        probed_duration, _ = await asyncio.to_thread(_probe_audio, audio_path)
        logger.info(
            "Sending audio to Whisper: ext=%s mime=%s bytes=%d duration=%s",
            audio_path.suffix.lower() or ".mp3",
            mime,
            size,
            _duration_text(probed_duration),
        )
        text, info = await self._whisper_request(data, filename, mime, errors, "audio")
        result = TranscriptionResult(
            text=text,
            language=info.get("language"),
            duration_seconds=info.get("duration") or probed_duration,
            attempts=1,
            status="ok" if text else "empty",
        )
        if not text or not is_whisper_hallucination(text):
            return result
        logger.warning(
            "Whisper output looks like a repetition loop (language=%s, words=%d): "
            "retrying once with language='ru'",
            result.language or "unknown",
            len(_normalized_words(text)),
        )
        retry_text, retry_info = await self._whisper_request(
            data, filename, mime, errors, "audio_retry", language="ru"
        )
        result.attempts = 2
        if retry_text and not is_whisper_hallucination(retry_text):
            result.text = retry_text
            result.language = retry_info.get("language") or "ru"
            result.duration_seconds = retry_info.get("duration") or result.duration_seconds
            return result
        logger.warning("Whisper retry with language='ru' is garbage too: transcript cleared")
        result.text = ""
        result.status = "hallucination"
        result.warning = "Распознавание речи вернуло зацикленный текст, транскрибация очищена"
        return result

    async def _read_slides(
        self, urls: list[str], errors: dict, client: httpx.AsyncClient
    ) -> list[str]:
        texts: list[str] = []
        if self.router is None:
            errors["vision"] = {"type": "AIConfigurationError", "message": "AI router is not set"}
            return texts
        for index, url in enumerate(urls[:MAX_SLIDES]):
            step = f"slide_{index + 1}"
            try:
                data = await fetch_limited(
                    url, max_bytes=self.max_slide_bytes, client=client
                )
            except (VideoEnrichmentError, SSRFError, httpx.HTTPError) as exc:
                self._record_error(errors, step, exc)
                continue
            mime = IMAGE_MIME.get(Path(urlsplit(url).path).suffix.lower(), "image/jpeg")
            try:
                response = await self.router.vision(
                    SLIDE_PROMPT, [ImageInput(data=data, mime_type=mime)]
                )
            except (AIConfigurationError, AIProviderError) as exc:
                self._record_error(errors, step, exc)
                continue
            text = response.text.strip()
            if text:
                texts.append(text)
        return texts

    async def _comments(self, url: str, errors: dict) -> tuple[list[dict], str]:
        if not self.comments_enabled:
            # Disabled: never call the downloader at all (saves a yt-dlp
            # request and memory on the small prod VM).
            return [], "disabled"
        try:
            comments = await asyncio.to_thread(self.downloader.comments, url, MAX_COMMENTS)
        except Exception as exc:  # comments are best-effort: never fail the pipeline
            self._record_error(errors, "comments", exc)
            return [], "unavailable"
        return comments, "ok" if comments else "empty"

    async def _scan_frames(self, url: str, workdir: Path, errors: dict, metadata: dict) -> str:
        """Optional 1-frame-per-second scan; disabled by VIDEO_FRAME_SCAN_ENABLED=false."""
        if not self.frame_scan_enabled:
            return "disabled"
        try:
            video = await asyncio.to_thread(self.downloader.download_video, url, workdir)
            if video is None:
                return "unavailable"
            frames = await asyncio.to_thread(_extract_frames, Path(video), workdir)
        except Exception as exc:
            self._record_error(errors, "frame_scan", exc)
            return "failed"
        texts: list[str] = []
        if self.router is not None:
            for index, frame in enumerate(frames):
                try:
                    data = await asyncio.to_thread(frame.read_bytes)
                    response = await self.router.vision(
                        SLIDE_PROMPT, [ImageInput(data=data, mime_type="image/jpeg")]
                    )
                except (AIConfigurationError, AIProviderError, OSError) as exc:
                    self._record_error(errors, f"frame_{index + 1}", exc)
                    continue
                if response.text.strip():
                    texts.append(response.text.strip())
        metadata["frame_texts"] = texts
        return "done"

    async def _youtube_oembed(self, url: str, client: httpx.AsyncClient) -> dict:
        """Best-effort YouTube oEmbed title/author when yt-dlp metadata fails.

        Only for YouTube URLs. The oEmbed URL itself goes through the same
        SSRF validation as any external URL and is fetched with a short
        timeout; any failure simply yields ``{}`` so the original metadata
        error stays the recorded reason. The request URL (which embeds the
        original video URL) is never logged.
        """
        if platform_for(url) != "youtube":
            return {}
        oembed_url = f"{YOUTUBE_OEMBED_URL}?{urlencode({'url': url, 'format': 'json'})}"
        try:
            safe_url = await async_validate_external_url(oembed_url)
            response = await client.get(
                safe_url, timeout=YOUTUBE_OEMBED_TIMEOUT_SECONDS
            )
        except (SSRFError, httpx.HTTPError, ValueError):
            logger.warning("YouTube oEmbed fallback request failed")
            return {}
        if response.status_code != 200:
            return {}
        try:
            payload = response.json()
        except ValueError:
            return {}
        if not isinstance(payload, dict):
            return {}
        result: dict = {}
        title = _text(payload.get("title"))[:512]
        author = _text(payload.get("author_name"))[:200]
        thumbnail = _text(payload.get("thumbnail_url"))[:2000]
        if title:
            result["title"] = title
        if author:
            result["author_name"] = author
        if thumbnail:
            result["thumbnail_url"] = thumbnail
        return result

    async def _summarize(
        self,
        info: dict,
        *,
        title: str,
        description: str,
        transcript: str,
        slide_texts: list[str],
        comments: list[dict],
        errors: dict,
        steps: dict,
    ) -> dict:
        if self.router is None:
            return {}
        # When comments are disabled they are never mixed into the prompt,
        # even if a caller handed some in.
        comments_text = (
            ""
            if not self.comments_enabled
            else " | ".join(
                f"{item.get('text', '')}" for item in comments[:10] if isinstance(item, dict)
            )
        )
        prompt = SUMMARY_PROMPT.format(
            title=title[:300],
            description=description[:2000],
            transcript=transcript[:6000],
            slides=" | ".join(slide_texts)[:3000],
            comments=comments_text[:2000],
        )
        try:
            response = await self.router.text(prompt)
        except (AIConfigurationError, AIProviderError) as exc:
            self._record_error(errors, "summary", exc)
            return {}
        steps["text"] = {"provider": response.provider, "model": response.model}
        data = _json_object(response.text)
        if not data:
            return {"summary": response.text.strip()[:4000]}
        return data

    async def run(
        self,
        url: str,
        *,
        title_hint: str = "",
        text_hint: str = "",
    ) -> VideoEnrichment:
        # Platform whitelist gate FIRST: no temp directory, no DNS and no
        # yt-dlp call for unsupported URLs — including legacy captures
        # queued before intake validation existed. The SSRF check of the
        # initial URL follows; redirects inside yt-dlp still require an
        # egress filter (Stage 9), so SSRF is not claimed solved here.
        ensure_supported_video_platform(url)
        await async_validate_external_url(url)
        workdir = await self._workdir()
        client = self.http_client or httpx.AsyncClient(timeout=20)
        errors: dict = {}
        steps: dict = {}
        status = "done"
        try:
            try:
                info = await asyncio.to_thread(self.downloader.metadata, url)
            except Exception as exc:
                self._record_error(errors, "metadata", exc)
                # YouTube bot-check wall ("Sign in to confirm you're not a
                # bot"): yt-dlp cannot read the metadata, but oEmbed still
                # gives the real title/author for the failed card.
                oembed = await self._youtube_oembed(url, client)
                hint = _strip_bare_url(title_hint, url)
                if hint and not _is_generic_video_title(hint):
                    failed_title = hint
                else:
                    failed_title = oembed.get("title") or hint or "Видео"
                comments_status = "disabled" if not self.comments_enabled else "skipped"
                failed_metadata: dict = {
                    "original_url": url,
                    "platform": platform_for(url),
                    "enrichment_status": "failed",
                    "enrichment_error": errors["metadata"]["message"],
                    "comments": [],
                    "comments_status": comments_status,
                }
                if oembed.get("author_name"):
                    failed_metadata["author_name"] = oembed["author_name"]
                    failed_metadata["uploader"] = oembed["author_name"]
                if oembed.get("thumbnail_url"):
                    failed_metadata["thumbnail_url"] = oembed["thumbnail_url"]
                return VideoEnrichment(
                    title=failed_title,
                    description=_strip_bare_url(text_hint, url),
                    comments=[],
                    comments_status=comments_status,
                    status="failed",
                    errors=errors,
                    metadata=failed_metadata,
                )
            info = info if isinstance(info, dict) else {}
            title = _text(info.get("title")) or title_hint or "Видео"
            # A bare URL (the usual case when the user just sent the link)
            # must never become the author description / summary fallback.
            description = _strip_bare_url(info.get("description"), url) or _strip_bare_url(
                text_hint, url
            )
            slides = _image_urls(info)
            transcript = ""
            slide_texts: list[str] = []
            audio_details: dict = {}
            transcription = TranscriptionResult()
            if slides:
                audio_details["status"] = "skipped"
                slide_texts = await self._read_slides(slides, errors, client)
            else:
                audio_path = await self._prepare_audio(
                    url, workdir, errors, audio_details, expected_duration=info.get("duration")
                )
                if audio_path is not None:
                    transcription = await self._transcribe(audio_path, errors)
                    transcript = transcription.text
            frame_meta: dict = {}
            frame_scan = await self._scan_frames(url, workdir, errors, frame_meta)
            comments, comments_status = await self._comments(url, errors)
            if description or transcript or any(slide_texts) or comments:
                data = await self._summarize(
                    info,
                    title=title,
                    description=description,
                    transcript=transcript,
                    slide_texts=slide_texts,
                    comments=comments,
                    errors=errors,
                    steps=steps,
                )
            else:
                # Nothing to summarize: never let the model retell noise.
                data = {
                    "description": NOTHING_RECOGNIZED_TEXT,
                    "summary": NOTHING_RECOGNIZED_TEXT,
                }
                steps["text"] = {"provider": None, "model": None, "status": "skipped"}
            summary = (
                _summary_text(data.get("summary"))
                or _strip_bare_url(description, url)
                or transcript[:500]
            )
            tags = _tags(data.get("tags"))
            short_description = _strip_bare_url(data.get("description"), url) or _strip_bare_url(
                description, url
            )
            final_title = title
            if (
                _is_generic_video_title(title)
                and short_description
                and short_description.strip() != NOTHING_RECOGNIZED_TEXT
                and not _is_generic_video_title(short_description)
            ):
                final_title = _truncate_video_title(short_description)
            if errors:
                status = "partial" if (final_title or transcript or slide_texts) else "failed"
            metadata = {
                "original_url": url,
                "platform": platform_for(url),
                "description": short_description,
                "summary": summary,
                "tags": tags,
                "transcript": transcript,
                "transcript_language": transcription.language,
                "transcript_duration_seconds": transcription.duration_seconds,
                "transcript_attempts": transcription.attempts,
                "transcript_status": transcription.status,
                "audio": audio_details,
                "slide_texts": slide_texts,
                "slide_count": len(slides),
                "comments": comments,
                "comments_status": comments_status,
                "uploader": _text(info.get("uploader")) or _text(info.get("channel")),
                "duration_seconds": info.get("duration")
                if isinstance(info.get("duration"), int | float)
                else None,
                "thumbnail_url": _text(info.get("thumbnail")) or None,
                "view_count": info.get("view_count")
                if isinstance(info.get("view_count"), int)
                else None,
                "like_count": info.get("like_count")
                if isinstance(info.get("like_count"), int)
                else None,
                "frame_scan": frame_scan,
                "frame_texts": frame_meta.get("frame_texts", []),
                "enrichment_status": status,
                "ai_steps": steps,
            }
            if transcription.warning:
                metadata["transcript_warning"] = transcription.warning
            if errors:
                metadata["enrichment_errors"] = errors
            return VideoEnrichment(
                title=final_title,
                description=short_description,
                summary=summary,
                tags=tags,
                transcript=transcript,
                slide_texts=slide_texts,
                comments=comments,
                comments_status=comments_status,
                status=status,
                metadata=metadata,
                errors=errors,
            )
        finally:
            if self.http_client is None:
                await client.aclose()
            await self._cleanup(workdir)
