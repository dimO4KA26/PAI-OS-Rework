"""Video enrichment: yt-dlp/ffmpeg in threads plus cloud audio/vision only.

No local ML models: transcription goes through ``AIRouter.audio`` and slide text
through ``AIRouter.vision``. Every blocking call is wrapped in ``asyncio.to_thread``.
"""

import asyncio
import json
import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin, urlsplit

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

SLIDE_PROMPT = (
    "Прочитай весь текст с этого изображения дословно, без выдуманных деталей. "
    "Если текста нет — ответь пустой строкой."
)
SUMMARY_PROMPT = (
    "Составь выжимку видео по фактам. Ответь строго JSON с полями "
    "description (короткое описание, 1 предложение), summary (выжимка 3-6 пунктов), "
    "tags (3-8 коротких тегов). Не придумывай факты, которых нет во вводе.\n\n"
    "Заголовок: {title}\nОписание автора: {description}\n"
    "Транскрибация: {transcript}\nТекст слайдов: {slides}\nКомментарии: {comments}"
)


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


def _error(errors: dict, step: str, exc: BaseException) -> None:
    errors[step] = {
        "type": type(exc).__name__,
        "message": mask_secrets(str(exc))[:500],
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

    def __init__(self, *, ffmpeg_location: str | None = None) -> None:
        self.ffmpeg_location = ffmpeg_location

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
        options.update(extra)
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
        ensure_supported_video_platform(url)
        yt_dlp = self._load()
        template = str(Path(workdir) / f"{kind}.%(ext)s")
        limit = MAX_AUDIO_BYTES if kind == "audio" else MAX_VIDEO_BYTES
        options = self._opts(
            outtmpl=template,
            noplaylist=True,
            max_filesize=limit,
            progress_hooks=[_size_limit_hook(limit)],
        )
        if kind == "audio":
            options["format"] = "bestaudio/best"
            options["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "64",
                }
            ]
        else:
            options["format"] = "worst[ext=mp4]/worst/best"
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.extract_info(url, download=True)
        files = sorted(Path(workdir).glob(f"{kind}.*"))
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


def _tags(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    tags: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            tags.append(item.strip().lstrip("#")[:40])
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
        max_slide_bytes: int = MAX_SLIDE_BYTES,
    ) -> None:
        self.router = router
        self.downloader = downloader or YtDlpDownloader()
        self.temp_dir = Path(temp_dir) if temp_dir else None
        self.http_client = http_client
        self.frame_scan_enabled = frame_scan_enabled
        self.max_slide_bytes = max_slide_bytes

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

    async def _transcribe(self, audio_path: Path, errors: dict) -> str:
        if self.router is None:
            errors["audio"] = {"type": "AIConfigurationError", "message": "AI router is not set"}
            return ""
        if not audio_path.is_file():
            return ""
        size = await asyncio.to_thread(lambda: audio_path.stat().st_size)
        if size > MAX_AUDIO_BYTES:
            errors["audio"] = {"type": "VideoEnrichmentError", "message": "Audio is too large"}
            return ""
        data = await asyncio.to_thread(audio_path.read_bytes)
        suffix = audio_path.suffix.lower() or ".mp3"
        mime = "audio/ogg" if suffix == ".ogg" else "audio/mpeg"
        try:
            response = await self.router.audio(
                data, audio_filename=f"audio{suffix}", audio_mime_type=mime
            )
        except (AIConfigurationError, AIProviderError) as exc:
            _error(errors, "audio", exc)
            return ""
        return response.text.strip()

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
                _error(errors, step, exc)
                continue
            mime = IMAGE_MIME.get(Path(urlsplit(url).path).suffix.lower(), "image/jpeg")
            try:
                response = await self.router.vision(
                    SLIDE_PROMPT, [ImageInput(data=data, mime_type=mime)]
                )
            except (AIConfigurationError, AIProviderError) as exc:
                _error(errors, step, exc)
                continue
            text = response.text.strip()
            if text:
                texts.append(text)
        return texts

    async def _comments(self, url: str, errors: dict) -> tuple[list[dict], str]:
        try:
            comments = await asyncio.to_thread(self.downloader.comments, url, MAX_COMMENTS)
        except Exception as exc:  # comments are best-effort: never fail the pipeline
            _error(errors, "comments", exc)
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
            _error(errors, "frame_scan", exc)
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
                    _error(errors, f"frame_{index + 1}", exc)
                    continue
                if response.text.strip():
                    texts.append(response.text.strip())
        metadata["frame_texts"] = texts
        return "done"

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
        comments_text = " | ".join(
            f"{item.get('text', '')}" for item in comments[:10] if isinstance(item, dict)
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
            _error(errors, "summary", exc)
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
                _error(errors, "metadata", exc)
                return VideoEnrichment(
                    title=title_hint or "Видео",
                    description=text_hint,
                    status="failed",
                    errors=errors,
                    metadata={
                        "original_url": url,
                        "platform": platform_for(url),
                        "enrichment_status": "failed",
                        "enrichment_error": errors["metadata"]["message"],
                    },
                )
            info = info if isinstance(info, dict) else {}
            title = _text(info.get("title")) or title_hint or "Видео"
            description = _text(info.get("description")) or text_hint
            slides = _image_urls(info)
            transcript = ""
            slide_texts: list[str] = []
            if slides:
                slide_texts = await self._read_slides(slides, errors, client)
            else:
                try:
                    audio_path = await asyncio.to_thread(
                        self.downloader.download_audio, url, workdir
                    )
                except Exception as exc:
                    _error(errors, "audio_download", exc)
                    audio_path = None
                if audio_path:
                    transcript = await self._transcribe(Path(audio_path), errors)
            frame_meta: dict = {}
            frame_scan = await self._scan_frames(url, workdir, errors, frame_meta)
            comments, comments_status = await self._comments(url, errors)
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
            summary = _text(data.get("summary")) or description or transcript[:500]
            tags = _tags(data.get("tags"))
            short_description = _text(data.get("description")) or description
            if errors:
                status = "partial" if (title or transcript or slide_texts) else "failed"
            metadata = {
                "original_url": url,
                "platform": platform_for(url),
                "description": short_description,
                "summary": summary,
                "tags": tags,
                "transcript": transcript,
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
            if errors:
                metadata["enrichment_errors"] = errors
            return VideoEnrichment(
                title=title,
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
