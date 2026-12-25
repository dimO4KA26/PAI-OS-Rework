"""Video pipeline: cloud AI, best-effort comments, slides, flags and temp cleanup."""

import json
import socket
from pathlib import Path

import httpx
import pytest

from app.ai import AIConfigurationError, AIResponse, AIRole
from app.core.config import Settings
from app.db import Capture, session_scope
from app.db.repositories import CaptureRepository, UserRepository
from app.services.captures import VideoCaptureProcessor

VIDEO_URL = "https://www.youtube.com/watch?v=abc123"


@pytest.fixture(autouse=True)
def _public_dns(monkeypatch):
    """Every hostname resolves to a public IP: tests never touch real DNS."""

    def fake_getaddrinfo(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
SLIDE_URLS = ["https://93.184.216.34/slide1.jpg", "https://93.184.216.34/slide2.jpg"]
INFO = {
    "title": "Полезный клип",
    "description": "Описание автора",
    "duration": 42,
    "uploader": "author",
    "thumbnail": "https://93.184.216.34/thumb.jpg",
}


class FakeRouter:
    def __init__(self, *, unavailable=(), summary=None, vision_text="Текст со слайда"):
        self.unavailable = set(unavailable)
        self.calls = []
        self.summary = summary
        self.vision_text = vision_text

    async def audio(self, audio, **kwargs):
        self.calls.append(("audio", audio))
        if "audio" in self.unavailable:
            raise AIConfigurationError("Audio provider is not configured")
        return AIResponse("spoken words", "groq", "whisper", AIRole.audio)

    async def vision(self, prompt, images):
        self.calls.append(("vision", prompt))
        if "vision" in self.unavailable:
            raise AIConfigurationError("Vision provider is not configured")
        return AIResponse(self.vision_text, "gemini", "flash", AIRole.vision)

    async def text(self, prompt):
        self.calls.append(("text", prompt))
        if "text" in self.unavailable:
            raise AIConfigurationError("Text provider is not configured")
        payload = self.summary or {
            "description": "Короткое описание",
            "summary": "Главная мысль видео",
            "tags": ["лайфхак", "#учёба"],
        }
        return AIResponse(json.dumps(payload, ensure_ascii=False), "gemini", "flash", AIRole.text)


class FakeDownloader:
    def __init__(
        self,
        *,
        info=None,
        comments=None,
        metadata_error=None,
        comments_error=None,
        audio=True,
    ):
        self.info = INFO if info is None else info
        self.comments_data = comments or []
        self.metadata_error = metadata_error
        self.comments_error = comments_error
        self.audio = audio
        self.calls = []

    def metadata(self, url):
        self.calls.append("metadata")
        if self.metadata_error:
            raise self.metadata_error
        return self.info

    def comments(self, url, limit):
        self.calls.append("comments")
        if self.comments_error:
            raise self.comments_error
        return self.comments_data

    def download_audio(self, url, workdir):
        self.calls.append("download_audio")
        if not self.audio:
            return None
        path = Path(workdir) / "audio.mp3"
        path.write_bytes(b"ID3-audio")
        return path

    def download_video(self, url, workdir):
        self.calls.append("download_video")
        return None


def image_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"jpeg-bytes", headers={"content-type": "image/jpeg"})


async def create_capture(database, payload):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        capture = await CaptureRepository(session).create(user.id, "video", payload)
        return capture.id


async def process(database, capture_id, processor):
    async with session_scope(database) as session:
        capture = await session.get(Capture, capture_id)
        result = await processor.process(capture, session)
        # The worker normally stores the result via mark_done(); mirror it here.
        capture.payload = {**(capture.payload or {}), "result": result}
        await session.flush()
        return result


async def entry_for(database, capture_id):
    from sqlalchemy import select

    from app.db.models import Entry

    async with session_scope(database) as session:
        return await session.scalar(select(Entry).where(Entry.capture_id == capture_id))


@pytest.mark.asyncio
async def test_video_metadata_transcript_summary_and_cleanup(database, capture_paths):
    video_root = capture_paths[0]
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter()
    downloader = FakeDownloader(comments=[{"author": "a", "text": "круто", "like_count": 3}])
    processor = VideoCaptureProcessor(
        router, settings=Settings(), temp_dir=video_root, downloader=downloader
    )
    result = await process(database, capture_id, processor)
    assert result["enrichment_status"] == "done"
    assert result["comments_status"] == "ok"
    entry = await entry_for(database, capture_id)
    assert entry.kind == "video" and entry.url == VIDEO_URL
    assert entry.title == "Полезный клип"
    assert entry.summary == "Главная мысль видео"
    assert "spoken words" in entry.content
    metadata = entry.metadata_json
    assert metadata["tags"] == ["лайфхак", "учёба"]
    assert metadata["platform"] == "youtube"
    assert metadata["comments"][0]["text"] == "круто"
    assert metadata["frame_scan"] == "disabled"
    assert "download_video" not in downloader.calls
    assert list(video_root.iterdir()) == []


@pytest.mark.asyncio
async def test_tiktok_slides_are_read_by_cloud_vision(database, capture_paths):
    video_root = capture_paths[0]
    info = {
        "_type": "playlist",
        "title": "Слайды",
        "entries": [
            {"url": SLIDE_URLS[0], "ext": "jpg"},
            {"url": SLIDE_URLS[1], "ext": "jpg"},
        ],
    }
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter(vision_text="Текст со слайда")
    downloader = FakeDownloader(info=info)
    http = httpx.AsyncClient(transport=httpx.MockTransport(image_handler))
    try:
        processor = VideoCaptureProcessor(
            router,
            settings=Settings(),
            temp_dir=video_root,
            downloader=downloader,
            http_client=http,
        )
        await process(database, capture_id, processor)
    finally:
        await http.aclose()
    entry = await entry_for(database, capture_id)
    assert entry.metadata_json["slide_texts"] == ["Текст со слайда", "Текст со слайда"]
    assert entry.metadata_json["slide_count"] == 2
    assert "Текст со слайда" in entry.content
    assert "download_audio" not in downloader.calls
    assert [call[0] for call in router.calls].count("vision") == 2
    assert list(video_root.iterdir()) == []


@pytest.mark.asyncio
async def test_comments_failure_degrades_without_losing_card(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    downloader = FakeDownloader(comments_error=RuntimeError("comments disabled by YouTube"))
    processor = VideoCaptureProcessor(
        FakeRouter(), settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
    )
    result = await process(database, capture_id, processor)
    assert result["comments_status"] == "unavailable"
    assert result["enrichment_status"] == "partial"
    entry = await entry_for(database, capture_id)
    assert entry.metadata_json["comments"] == []
    assert entry.metadata_json["enrichment_errors"]["comments"]["type"] == "RuntimeError"
    assert entry.summary == "Главная мысль видео"


@pytest.mark.asyncio
async def test_frame_scan_flag_is_off_by_default(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    settings = Settings()
    assert settings.video_frame_scan_enabled is False
    downloader = FakeDownloader()
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            FakeRouter(), settings=settings, temp_dir=capture_paths[0], downloader=downloader
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.metadata_json["frame_scan"] == "disabled"
    assert "download_video" not in downloader.calls


@pytest.mark.asyncio
async def test_frame_scan_uses_video_only_when_flag_is_on(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    downloader = FakeDownloader()
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            FakeRouter(),
            settings=Settings(video_frame_scan_enabled=True),
            temp_dir=capture_paths[0],
            downloader=downloader,
        ),
    )
    entry = await entry_for(database, capture_id)
    assert "download_video" in downloader.calls
    assert entry.metadata_json["frame_scan"] in {"unavailable", "failed"}
    assert list(capture_paths[0].iterdir()) == []


@pytest.mark.asyncio
async def test_yt_dlp_failure_keeps_original_url_and_error(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL, "title": "Мой клип"})
    downloader = FakeDownloader(metadata_error=RuntimeError("yt-dlp is not installed"))
    result = await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            FakeRouter(), settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
        ),
    )
    assert result["enrichment_status"] == "failed"
    entry = await entry_for(database, capture_id)
    assert entry.url == VIDEO_URL
    assert entry.kind == "video"
    assert entry.metadata_json["enrichment_status"] == "failed"
    assert "yt-dlp" in entry.metadata_json["enrichment_error"]
    assert list(capture_paths[0].iterdir()) == []


@pytest.mark.asyncio
async def test_ai_unavailable_still_saves_metadata_card(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    downloader = FakeDownloader(comments=[])
    router = FakeRouter(unavailable={"audio", "text"})
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.url == VIDEO_URL
    assert entry.title == "Полезный клип"
    assert entry.metadata_json["description"] == "Описание автора"
    assert entry.metadata_json["enrichment_status"] == "partial"
    assert entry.metadata_json["enrichment_errors"]["audio"]["type"] == "AIConfigurationError"
    assert list(capture_paths[0].iterdir()) == []


@pytest.mark.asyncio
async def test_video_worker_reenrich_updates_existing_entry(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter()
    downloader = FakeDownloader()
    processor = VideoCaptureProcessor(
        router, settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
    )
    first = await process(database, capture_id, processor)
    second = await process(database, capture_id, processor)
    assert first["entry_id"] == second["entry_id"]
    assert router.calls and downloader.calls
    async with session_scope(database) as session:
        from sqlalchemy import select

        from app.db.models import Entry

        entries = list((await session.scalars(select(Entry))).all())
        assert len(entries) == 1


# ---------------------------------------------------------------------------
# Shared video platform whitelist + download size hard limits.
# ---------------------------------------------------------------------------
def test_video_platform_whitelist_is_shared_and_strict():
    from app.bot.handlers import is_video_url
    from app.core.net import SSRFError
    from app.services.video import YtDlpDownloader, platform_for
    from app.services.video_platforms import is_supported_video_url, video_platform_for_url

    cases = {
        "https://www.youtube.com/watch?v=x": "youtube",
        "https://youtu.be/x": "youtube",
        "https://music.youtube.com/watch?v=x": "youtube",
        "https://www.youtube-nocookie.com/embed/x": "youtube",
        "https://vt.tiktok.com/ZS123/": "tiktok",
        "https://vm.tiktok.com/ZS123/": "tiktok",
        "https://www.instagram.com/reel/x/": "instagram",
        "https://vimeo.com/123": None,
        "https://93.184.216.34/video.mp4": None,
        "https://nottiktok.com/x": None,
        "https://youtube.com.evil.example/x": None,
        "https://notyoutu.be/x": None,
        "not-a-url": None,
    }
    for url, platform in cases.items():
        assert video_platform_for_url(url) == platform, url
        assert platform_for(url) == platform, url
        assert is_supported_video_url(url) == (platform is not None), url
        assert is_video_url(url) == (platform is not None), url

    # yt-dlp options: one video only, even for metadata extraction.
    options = YtDlpDownloader()._opts(skip_download=True)
    assert options["noplaylist"] is True

    # Private/loopback targets are rejected before yt-dlp is even loaded.
    downloader = YtDlpDownloader()
    for method in (downloader.metadata, downloader.comments):
        with pytest.raises(SSRFError):
            method("http://127.0.0.1:8000/video")
    with pytest.raises(SSRFError):
        downloader.download_audio("http://169.254.169.254/video", Path("."))
    # Public but non-whitelisted targets are rejected by the downloader's
    # own platform gate (duplicated check), also before yt-dlp loads.
    from app.services.video import VideoEnrichmentError, ensure_supported_video_platform

    for method in (downloader.metadata, downloader.comments):
        with pytest.raises(VideoEnrichmentError):
            method("https://93.184.216.34/video")
    with pytest.raises(VideoEnrichmentError):
        downloader.download_audio("https://vimeo.com/123456", Path("."))
    with pytest.raises(VideoEnrichmentError):
        ensure_supported_video_platform("https://example.com/video")
    assert ensure_supported_video_platform("https://vt.tiktok.com/ZS123/") == "tiktok"


def test_size_limit_hook_aborts_oversized_downloads():
    from app.services.video import MAX_AUDIO_BYTES, VideoEnrichmentError, _size_limit_hook

    hook = _size_limit_hook(1000)
    hook({"status": "downloading", "downloaded_bytes": 999, "total_bytes": 1000})
    hook({"status": "downloading", "downloaded_bytes": 10, "total_bytes_estimate": 1000})
    hook({"status": "finished", "downloaded_bytes": 5000})  # not downloading: ignored
    hook({"status": "downloading"})  # unknown sizes: nothing to enforce yet
    with pytest.raises(VideoEnrichmentError):
        hook({"status": "downloading", "downloaded_bytes": 1001})
    with pytest.raises(VideoEnrichmentError):
        hook({"status": "downloading", "downloaded_bytes": 1, "total_bytes": 1001})
    with pytest.raises(VideoEnrichmentError):
        hook({"status": "downloading", "downloaded_bytes": 1, "total_bytes_estimate": 1001})
    assert MAX_AUDIO_BYTES == 25 * 1024 * 1024


def test_download_options_carry_size_caps(tmp_path, monkeypatch):
    """_download passes max_filesize + progress hook sized per target kind."""
    from app.services.video import MAX_AUDIO_BYTES, MAX_VIDEO_BYTES, YtDlpDownloader

    captured: dict = {}

    class FakeYDL:
        def __init__(self, options):
            captured.update(options)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=True):
            return {}

    class FakeModule:
        YoutubeDL = FakeYDL

    downloader = YtDlpDownloader()
    monkeypatch.setattr(downloader, "_load", lambda: FakeModule)
    # Whitelisted URL (DNS stubbed by the module fixture) reaches yt-dlp.
    assert downloader.download_audio(VIDEO_URL, tmp_path) is None
    assert captured["max_filesize"] == MAX_AUDIO_BYTES
    assert captured["noplaylist"] is True
    assert captured["progress_hooks"]
    captured.clear()
    assert downloader.download_video(VIDEO_URL, tmp_path) is None
    assert captured["max_filesize"] == MAX_VIDEO_BYTES
    assert captured["progress_hooks"]
    # Non-whitelisted public URL: rejected before YoutubeDL is constructed.
    from app.services.video import VideoEnrichmentError

    captured.clear()
    with pytest.raises(VideoEnrichmentError):
        downloader.download_video("https://vimeo.com/123456", tmp_path)
    assert captured == {}


# ---------------------------------------------------------------------------
# Whitelist gate inside VideoPipeline itself (defense in depth for legacy
# captures already queued in the DB before intake validation existed).
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_pipeline_rejects_unsupported_platform_before_downloader_and_tempdir(
    capture_paths,
):
    from app.services.video import VideoEnrichmentError, VideoPipeline

    for url in (
        "https://93.184.216.34/video.mp4",  # public IP literal, not a platform
        "https://vimeo.com/123456789",  # public host, unsupported platform
        "https://youtube.com.evil.example/watch?v=abc",  # look-alike host
    ):
        downloader = FakeDownloader()
        temp_root = capture_paths[0]
        before = set(temp_root.iterdir())
        pipeline = VideoPipeline(
            FakeRouter(), downloader=downloader, temp_dir=temp_root
        )
        with pytest.raises(VideoEnrichmentError):
            await pipeline.run(url)
        assert downloader.calls == [], url  # yt-dlp adapter never touched
        assert set(temp_root.iterdir()) == before, url  # no temp dir created


@pytest.mark.asyncio
async def test_pipeline_accepts_supported_platforms(capture_paths):
    from app.services.video import VideoPipeline

    for url in (
        "https://www.youtube.com/watch?v=abc123",
        "https://youtu.be/abc123",
        "https://vt.tiktok.com/ZS123/",
        "https://www.instagram.com/reel/xyz/",
    ):
        downloader = FakeDownloader()
        pipeline = VideoPipeline(
            FakeRouter(), downloader=downloader, temp_dir=capture_paths[0]
        )
        result = await pipeline.run(url)
        assert result.status == "done", url
        assert downloader.calls and downloader.calls[0] == "metadata", url
        assert result.metadata["platform"] in {"youtube", "tiktok", "instagram"}


@pytest.mark.asyncio
async def test_legacy_capture_with_unsupported_url_fails_without_download(
    database, capture_paths
):
    """A pre-whitelist queued Capture ends failed; nothing is downloaded."""
    from app.workers.video_worker import VideoWorker

    capture_id = await create_capture(database, {"url": "https://vimeo.com/123456789"})
    downloader = FakeDownloader()
    processor = VideoCaptureProcessor(
        FakeRouter(), settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
    )
    worker = VideoWorker(database, processor, temp_dir=capture_paths[0])
    assert await worker.run_once() == capture_id
    async with session_scope(database) as session:
        capture = await session.get(Capture, capture_id)
        assert capture is not None and capture.status == "failed"
        assert "Unsupported video platform" in (capture.error or "")
    assert downloader.calls == []  # no yt-dlp, no downloads at all
    assert await entry_for(database, capture_id) is None
    assert list(capture_paths[0].iterdir()) == []
