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
# Real mp3 clips are tens of KiB; a fake payload must not look "suspiciously
# small", otherwise the pipeline correctly falls back to ffmpeg recovery.
AUDIO_PAYLOAD = b"ID3" + b"\x00" * (8 * 1024)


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
    def __init__(
        self,
        *,
        unavailable=(),
        summary=None,
        vision_text="Текст со слайда",
        audio_texts=None,
    ):
        self.unavailable = set(unavailable)
        self.calls = []
        self.summary = summary
        self.vision_text = vision_text
        self.audio_texts = list(audio_texts) if audio_texts else ["spoken words"]
        self.audio_kwargs: list[dict] = []

    async def audio(self, audio, **kwargs):
        self.calls.append(("audio", audio))
        self.audio_kwargs.append(kwargs)
        if "audio" in self.unavailable:
            raise AIConfigurationError("Audio provider is not configured")
        index = min(len(self.audio_kwargs) - 1, len(self.audio_texts) - 1)
        text = self.audio_texts[index]
        if isinstance(text, Exception):
            raise text
        return AIResponse(
            text=text,
            provider="groq",
            model="whisper-large-v3-turbo",
            role=AIRole.audio,
            raw={"language": kwargs.get("audio_language") or "english", "duration": 21.5},
            language=kwargs.get("audio_language") or "english",
            duration=21.5,
        )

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
        audio_payload=None,
        video_payload=None,
    ):
        self.info = INFO if info is None else info
        self.comments_data = comments or []
        self.metadata_error = metadata_error
        self.comments_error = comments_error
        self.audio = audio
        self.audio_payload = AUDIO_PAYLOAD if audio_payload is None else audio_payload
        self.video_payload = video_payload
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
        path.write_bytes(self.audio_payload)
        return path

    def download_video(self, url, workdir):
        self.calls.append("download_video")
        if self.video_payload is None:
            return None
        path = Path(workdir) / "video.mp4"
        path.write_bytes(self.video_payload)
        return path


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
        router,
        settings=Settings(video_comments_enabled=True),
        temp_dir=video_root,
        downloader=downloader,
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
        FakeRouter(),
        settings=Settings(video_comments_enabled=True),
        temp_dir=capture_paths[0],
        downloader=downloader,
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
    # oEmbed fallback gets a mock 404 so the test never touches the network.
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(404, json={}))
    )
    try:
        result = await process(
            database,
            capture_id,
            VideoCaptureProcessor(
                FakeRouter(),
                settings=Settings(),
                temp_dir=capture_paths[0],
                downloader=downloader,
                http_client=http,
            ),
        )
    finally:
        await http.aclose()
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


# ---------------------------------------------------------------------------
# Audio preparation: MIME by real extension, safe metadata, empty-file recovery.
# ---------------------------------------------------------------------------
def test_audio_mime_type_follows_real_extension():
    from app.services.video import audio_mime_type

    expected = {
        "audio.mp3": "audio/mpeg",
        ".mp3": "audio/mpeg",
        "/tmp/dir/audio.MP3": "audio/mpeg",
        "audio.m4a": "audio/mp4",
        "audio.mp4": "audio/mp4",
        "audio.webm": "audio/webm",
        "audio.ogg": "audio/ogg",
        "audio.opus": "audio/ogg",
        "audio.wav": "audio/wav",
        "audio.flac": "audio/flac",
    }
    for filename, mime in expected.items():
        assert audio_mime_type(filename) == mime, filename
        assert audio_mime_type(Path(filename)) == mime, filename
    # Unknown/missing extension keeps the Whisper-friendly mp3 default.
    assert audio_mime_type("audio") == "audio/mpeg"


def test_yt_dlp_audio_postprocessor_keeps_quality_and_16khz_mono(tmp_path, monkeypatch):
    """mp3 at 128 kbps (not 64) plus 16 kHz mono — the Whisper native input."""
    from app.services.video import AUDIO_POSTPROCESSOR_ARGS, YtDlpDownloader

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
    assert downloader.download_audio(VIDEO_URL, tmp_path) is None
    postprocessor = captured["postprocessors"][0]
    assert postprocessor["key"] == "FFmpegExtractAudio"
    assert postprocessor["preferredcodec"] == "mp3"
    assert postprocessor["preferredquality"] == "128"
    assert captured["postprocessor_args"] == list(AUDIO_POSTPROCESSOR_ARGS)
    assert AUDIO_POSTPROCESSOR_ARGS == ("-ar", "16000", "-ac", "1")


@pytest.mark.asyncio
async def test_audio_metadata_is_logged_without_url_or_tokens(
    database, capture_paths, caplog, monkeypatch
):
    """Safe audio diagnostics in logs: extension, MIME, bytes, duration only."""
    import logging

    from app.services import video as video_module

    monkeypatch.setattr(video_module, "_probe_audio", lambda path: (21.5, True))
    caplog.set_level(logging.INFO, logger="app.services.video")
    capture_id = await create_capture(
        database, {"url": "https://vt.tiktok.com/ZS123/?token=SECRET-TOKEN"}
    )
    router = FakeRouter()
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=FakeDownloader()
        ),
    )
    assert "Audio downloaded: ext=.mp3 mime=audio/mpeg bytes=" in caplog.text
    assert "duration=21.5s" in caplog.text
    assert "Sending audio to Whisper: ext=.mp3 mime=audio/mpeg" in caplog.text
    assert "SECRET-TOKEN" not in caplog.text
    assert "ZS123" not in caplog.text
    assert router.audio_kwargs[0]["audio_mime_type"] == "audio/mpeg"
    assert router.audio_kwargs[0]["audio_filename"] == "audio.mp3"


@pytest.mark.asyncio
async def test_empty_audio_download_is_recovered_from_video_by_ffmpeg(
    database, capture_paths, monkeypatch
):
    """A tiny/broken audio file falls back to ffmpeg extraction from the video."""
    from app.services import video as video_module

    recovered_payload = b"ID3" + b"\x00" * (8 * 1024)

    def fake_extract(source: Path, workdir: Path) -> Path:
        assert source.name == "video.mp4"
        target = Path(workdir) / "recovered.mp3"
        target.write_bytes(recovered_payload)
        return target

    monkeypatch.setattr(video_module, "_extract_audio_ffmpeg", fake_extract)
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    downloader = FakeDownloader(audio_payload=b"ID3", video_payload=b"\x00\x00\x00 ftypmp42")
    router = FakeRouter()
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
        ),
    )
    entry = await entry_for(database, capture_id)
    audio_meta = entry.metadata_json["audio"]
    assert audio_meta["status"] == "recovered"
    assert audio_meta["source"] == "ffmpeg-video"
    assert audio_meta["extension"] == ".mp3"
    assert audio_meta["mime_type"] == "audio/mpeg"
    assert audio_meta["bytes"] == len(recovered_payload)
    assert "video" not in audio_meta  # no URLs, no tokens in metadata
    assert "download_video" in downloader.calls
    # The recovered file is what gets transcoded, and the card keeps the text.
    assert router.audio_kwargs[0]["audio_filename"] == "audio.mp3"
    assert "spoken words" in entry.content
    assert entry.metadata_json["transcript_status"] == "ok"
    assert list(capture_paths[0].iterdir()) == []


@pytest.mark.asyncio
async def test_unreadable_audio_track_triggers_ffmpeg_recovery(
    database, capture_paths, monkeypatch
):
    """ffprobe proving "no audio stream" is enough to re-extract from the video."""
    from app.services import video as video_module

    monkeypatch.setattr(video_module, "_probe_audio", lambda path: (None, False))

    def fake_extract(source: Path, workdir: Path) -> Path:
        target = Path(workdir) / "recovered.mp3"
        target.write_bytes(AUDIO_PAYLOAD)
        return target

    monkeypatch.setattr(video_module, "_extract_audio_ffmpeg", fake_extract)
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    downloader = FakeDownloader(video_payload=b"\x00\x00\x00 ftypmp42")
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            FakeRouter(), settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.metadata_json["audio"]["source"] == "ffmpeg-video"
    assert "spoken words" in entry.content


@pytest.mark.asyncio
async def test_broken_audio_without_video_keeps_card_and_skips_transcription(
    database, capture_paths
):
    from app.services.video import NOTHING_RECOGNIZED_TEXT

    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter()
    downloader = FakeDownloader(info={"title": "Тихий клип"}, audio_payload=b"ID3")
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.metadata_json["audio"]["status"] == "empty"
    assert entry.metadata_json["transcript"] == ""
    assert router.audio_kwargs == []  # nothing garbage was sent to Whisper
    assert entry.summary == NOTHING_RECOGNIZED_TEXT
    assert entry.metadata_json["tags"] == []
    assert "text" not in [call[0] for call in router.calls]  # model never retells noise
    assert entry.title == "Тихий клип"


# ---------------------------------------------------------------------------
# Whisper hallucination guard: pure detector + one retry with language="ru".
# ---------------------------------------------------------------------------
def test_is_whisper_hallucination_flags_repetition_loops():
    from app.services.video import is_whisper_hallucination

    loops = [
        "so Thank you. so Thank you. Thank you…",
        "Thank you. Thank you. Thank you. Thank you.",
        "Thank you so much. Thank you so much. Thank you so much. Thank you so much.",
        "Продолжение следует. Продолжение следует. Продолжение следует.",
        "so thank you so thank you so thank you thank you",
        # Long noise with almost no unique words.
        "и и и вот вот вот так так так ну ну ну да да да вот вот так так ну",
    ]
    for text in loops:
        assert is_whisper_hallucination(text) is True, text


def test_is_whisper_hallucination_keeps_normal_speech():
    from app.services.video import is_whisper_hallucination

    normal = [
        "Сегодня разберём три упражнения на спину и покажем правильную технику тяги.",
        "В этом видео я расскажу, как готовить пасту с томатами и базиликом за двадцать минут.",
        "Смотри, какая штука: берёшь обычный шуруповёрт и получается почти как новый.",
        "Thank you for watching this video, please subscribe to the channel for more tutorials.",
        "Today we test three different ways to sharpen a knife at home without special tools.",
        # Short but legitimate: nothing to judge on repetition alone.
        "Спасибо!",
        "Thank you.",
    ]
    for text in normal:
        assert is_whisper_hallucination(text) is False, text


@pytest.mark.asyncio
async def test_pipeline_retries_with_russian_language_after_hallucination(database, capture_paths):
    """Auto-detect loop → exactly one retry with language="ru" → Russian text wins."""
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter(
        audio_texts=[
            "so Thank you. so Thank you. Thank you…",
            "Сегодня разберём три упражнения на спину и покажем правильную технику тяги.",
        ]
    )
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=FakeDownloader()
        ),
    )
    entry = await entry_for(database, capture_id)
    assert len(router.audio_kwargs) == 2
    assert router.audio_kwargs[0]["audio_language"] is None  # auto-detect first
    assert router.audio_kwargs[1]["audio_language"] == "ru"  # single retry
    metadata = entry.metadata_json
    assert metadata["transcript_attempts"] == 2
    assert metadata["transcript_language"] == "ru"
    assert metadata["transcript_status"] == "ok"
    assert "упражнения на спину" in metadata["transcript"]
    assert "Thank you" not in metadata["transcript"]
    assert "Thank you" not in entry.content
    assert "transcript_warning" not in metadata


@pytest.mark.asyncio
async def test_pipeline_clears_transcript_when_retry_is_garbage_too(database, capture_paths):
    """A second hallucination must empty the transcript without failing the video."""
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter(
        audio_texts=["so Thank you. so Thank you. Thank you…", "Thank you. Thank you. Thank you."]
    )
    result = await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=FakeDownloader()
        ),
    )
    entry = await entry_for(database, capture_id)
    metadata = entry.metadata_json
    assert len(router.audio_kwargs) == 2
    assert metadata["transcript"] == ""
    assert metadata["transcript_status"] == "hallucination"
    assert metadata["transcript_warning"]
    assert "Thank you" not in entry.content
    assert result["enrichment_status"] == "done"  # soft warning, no crash
    assert list(capture_paths[0].iterdir()) == []


@pytest.mark.asyncio
async def test_failed_russian_retry_does_not_break_the_card(database, capture_paths):
    from app.ai import AIProviderError

    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter(
        audio_texts=[
            "so Thank you. so Thank you. Thank you…",
            AIProviderError("groq", "groq returned HTTP 500", status_code=500, retryable=False),
        ]
    )
    result = await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=FakeDownloader()
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.metadata_json["transcript"] == ""
    assert entry.metadata_json["transcript_status"] == "hallucination"
    assert entry.metadata_json["enrichment_errors"]["audio_retry"]["type"] == "AIProviderError"
    assert result["enrichment_status"] == "partial"
    assert entry.url == VIDEO_URL


# ---------------------------------------------------------------------------
# Clean SUMMARY_PROMPT: no service meta tags, honest text when nothing is known.
# ---------------------------------------------------------------------------
def test_service_meta_tags_never_reach_the_card():
    from app.services.video import SUMMARY_PROMPT, _tags, is_service_tag

    assert "нет слайдов" in SUMMARY_PROMPT
    assert "нет комментариев" in SUMMARY_PROMPT
    assert "Речь и текст на видео не распознаны" in SUMMARY_PROMPT
    tags = _tags(
        ["Thank you", "#повтор", "нет слайдов", "нет комментариев", "транскрибация",
         "ASR", "whisper", "лайфхак", "лайфхак", "  #учёба  "]
    )
    assert tags == ["лайфхак", "учёба"]
    for tag in ("Thank you", "повтор", "Нет слайдов", "нет комментариев", "транскрибация"):
        assert is_service_tag(tag) is True, tag
    for tag in ("лайфхак", "тренировки", "готовка"):
        assert is_service_tag(tag) is False, tag


@pytest.mark.asyncio
async def test_summary_prompt_is_clean_and_summary_removes_meta_tags(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter(
        summary={
            "description": "Короткое описание",
            "summary": "Главная мысль видео",
            "tags": ["#Thank you", "повтор", "нет слайдов", "нет комментариев", "учёба"],
        }
    )
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=FakeDownloader()
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.metadata_json["tags"] == ["учёба"]
    prompt = next(call[1] for call in router.calls if call[0] == "text")
    assert "Запрещены служебные пометки" in prompt
    assert "нет слайдов" in prompt
    assert "spoken words" in prompt


# ---------------------------------------------------------------------------
# TikTok separate-audio bug: muxed MP4 extraction, duration-mismatch
# recovery and guaranteed 16 kHz mono normalization for Whisper.
# ---------------------------------------------------------------------------
def test_duration_mismatch_thresholds():
    from app.services.video import _is_duration_mismatch

    # Prod case: 99s clip, 599.48s separate audio track.
    assert _is_duration_mismatch(599.48, 99) is True
    assert _is_duration_mismatch(10.0, 99) is True
    assert _is_duration_mismatch(99.3, 99) is False
    assert _is_duration_mismatch(None, 99) is False
    assert _is_duration_mismatch(599.48, None) is False
    # Boundaries of audio > expected * 1.25 + 5 (128.75 for a 99s clip).
    assert _is_duration_mismatch(128.7, 99) is False
    assert _is_duration_mismatch(128.8, 99) is True


def test_tiktok_audio_download_uses_muxed_mp4_not_separate_bestaudio(tmp_path, monkeypatch):
    """TikTok never requests ``bestaudio`` / the separate ``format_id=audio``.

    A muxed MP4 (video+audio) capped by MAX_VIDEO_BYTES is downloaded and
    its audio track extracted by the ffmpeg postprocessor. Non-TikTok
    downloads keep the old ``bestaudio/best`` behaviour untouched.
    """
    from app.services.video import (
        MAX_AUDIO_BYTES,
        MAX_VIDEO_BYTES,
        VIDEO_FORMAT,
        YtDlpDownloader,
    )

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

    tiktok_url = "https://www.tiktok.com/@user/video/7291234567890"
    assert downloader.download_audio(tiktok_url, tmp_path) is None
    fmt = captured["format"]
    assert "bestaudio" not in fmt
    assert "[vcodec!=none]" in fmt
    assert "[acodec!=none]" in fmt
    assert "[ext=mp4]" in fmt
    assert fmt.endswith("/worst[ext=mp4]/worst/best")
    assert captured["max_filesize"] == MAX_VIDEO_BYTES
    assert captured["noplaylist"] is True
    assert captured["progress_hooks"]
    postprocessor = captured["postprocessors"][0]
    assert postprocessor["key"] == "FFmpegExtractAudio"
    assert postprocessor["preferredcodec"] == "mp3"

    # Non-TikTok audio download is unchanged.
    captured.clear()
    assert downloader.download_audio(VIDEO_URL, tmp_path) is None
    assert captured["format"] == "bestaudio/best"
    assert captured["max_filesize"] == MAX_AUDIO_BYTES

    # The generic video download (also used for TikTok recovery) prefers a
    # muxed, audio-bearing MP4 and falls back to ``worst`` variants.
    captured.clear()
    assert downloader.download_video(VIDEO_URL, tmp_path) is None
    assert captured["format"] == VIDEO_FORMAT
    assert "[vcodec!=none]" in captured["format"]
    assert "[acodec!=none]" in captured["format"]
    assert captured["format"].endswith("/worst[ext=mp4]/worst/best")
    assert captured["max_filesize"] == MAX_VIDEO_BYTES


@pytest.mark.asyncio
async def test_tiktok_pipeline_extracts_audio_from_muxed_video_with_ffmpeg(
    capture_paths, monkeypatch
):
    """TikTok pipeline: no ``download_audio``, speech comes from the video."""
    from app.services import video as video_module
    from app.services.video import VideoPipeline

    recovered_payload = b"ID3" + b"\x00" * (8 * 1024)
    extract_calls: list[str] = []

    def fake_extract(source: Path, workdir: Path) -> Path:
        extract_calls.append(Path(source).name)
        target = Path(workdir) / "recovered.mp3"
        target.write_bytes(recovered_payload)
        return target

    durations = {
        "recovered.mp3": (99.3, True),
        "audio.mp3": (599.48, True),
        "video.mp4": (99.287, True),
    }
    monkeypatch.setattr(video_module, "_extract_audio_ffmpeg", fake_extract)
    monkeypatch.setattr(
        video_module, "_probe_audio", lambda path: durations.get(Path(path).name, (99.3, True))
    )
    normalize_calls: list[str] = []

    def fake_normalize(path: Path, workdir: Path) -> Path:
        normalize_calls.append(Path(path).name)
        return Path(path)

    monkeypatch.setattr(video_module, "_normalize_audio", fake_normalize)

    info = {"title": "TikTok клип", "duration": 99, "uploader": "author"}
    downloader = FakeDownloader(info=info, video_payload=b"\x00\x00\x00 ftypmp42")
    router = FakeRouter()
    pipeline = VideoPipeline(router, downloader=downloader, temp_dir=capture_paths[0])
    result = await pipeline.run("https://www.tiktok.com/@user/video/123?token=SECRET-TOKEN")

    assert extract_calls == ["video.mp4"]
    assert "download_audio" not in downloader.calls
    assert "download_video" in downloader.calls
    assert normalize_calls == ["recovered.mp3"]
    audio = result.metadata["audio"]
    assert audio["status"] == "recovered"
    assert audio["source"] == "ffmpeg-video"
    assert audio["duration_seconds"] == 99.3
    assert audio["video_duration_seconds"] == 99
    assert result.transcript == "spoken words"
    assert router.calls[0] == ("audio", recovered_payload)
    assert router.audio_kwargs[0]["audio_filename"] == "audio.mp3"
    assert list(capture_paths[0].iterdir()) == []


@pytest.mark.asyncio
async def test_duration_mismatch_recovers_audio_from_video(
    capture_paths, monkeypatch, caplog
):
    """99s video vs 599.5s downloaded audio -> re-extract from the video."""
    import logging

    from app.services import video as video_module
    from app.services.video import VideoPipeline

    recovered_payload = b"ID3" + b"\x01" * (8 * 1024)
    extract_calls: list[str] = []

    def fake_extract(source: Path, workdir: Path) -> Path:
        extract_calls.append(Path(source).name)
        target = Path(workdir) / "recovered.mp3"
        target.write_bytes(recovered_payload)
        return target

    durations = {
        "audio.mp3": (599.48, True),
        "recovered.mp3": (99.287, True),
        "video.mp4": (99.287, True),
    }
    monkeypatch.setattr(video_module, "_extract_audio_ffmpeg", fake_extract)
    monkeypatch.setattr(
        video_module, "_probe_audio", lambda path: durations.get(Path(path).name, (99.3, True))
    )
    monkeypatch.setattr(video_module, "_normalize_audio", lambda path, workdir: Path(path))
    caplog.set_level(logging.WARNING, logger="app.services.video")

    info = {"title": "Клип", "duration": 99, "uploader": "author"}
    downloader = FakeDownloader(info=info, video_payload=b"\x00\x00\x00 ftypmp42")
    router = FakeRouter()
    pipeline = VideoPipeline(router, downloader=downloader, temp_dir=capture_paths[0])
    result = await pipeline.run(VIDEO_URL + "&token=SECRET-TOKEN")

    assert "download_audio" in downloader.calls
    assert "download_video" in downloader.calls
    assert extract_calls == ["video.mp4"]
    audio = result.metadata["audio"]
    assert audio["status"] == "recovered"
    assert audio["source"] == "ffmpeg-video"
    assert audio["duration_seconds"] == 99.287
    assert audio["video_duration_seconds"] == 99
    assert audio["reason"] == "duration_mismatch"
    assert audio["recovery_reason"] == "duration_mismatch"
    # The recovered track (not the 599s separate audio) went to Whisper.
    assert router.calls[0] == ("audio", recovered_payload)
    assert result.transcript == "spoken words"
    assert "duration_mismatch" in caplog.text
    assert "SECRET-TOKEN" not in caplog.text
    assert list(capture_paths[0].iterdir()) == []


@pytest.mark.asyncio
async def test_matching_duration_does_not_redownload_video(capture_paths, monkeypatch):
    """99s video vs 99.3s audio: accepted as-is, video is never downloaded."""
    from app.services import video as video_module
    from app.services.video import VideoPipeline

    extract_calls: list[str] = []

    def fake_extract(source: Path, workdir: Path) -> Path:
        extract_calls.append(Path(source).name)
        target = Path(workdir) / "recovered.mp3"
        target.write_bytes(AUDIO_PAYLOAD)
        return target

    durations = {"audio.mp3": (99.3, True), "recovered.mp3": (99.3, True)}
    monkeypatch.setattr(video_module, "_extract_audio_ffmpeg", fake_extract)
    monkeypatch.setattr(
        video_module, "_probe_audio", lambda path: durations.get(Path(path).name, (99.3, True))
    )
    normalize_calls: list[str] = []

    def fake_normalize(path: Path, workdir: Path) -> Path:
        normalize_calls.append(Path(path).name)
        return Path(path)

    monkeypatch.setattr(video_module, "_normalize_audio", fake_normalize)

    info = {"title": "Клип", "duration": 99, "uploader": "author"}
    # A video payload exists, so an erroneous recovery would succeed —
    # the assertions below prove it was never even attempted.
    downloader = FakeDownloader(info=info, video_payload=b"\x00\x00\x00 ftypmp42")
    router = FakeRouter()
    pipeline = VideoPipeline(router, downloader=downloader, temp_dir=capture_paths[0])
    result = await pipeline.run(VIDEO_URL)

    assert "download_audio" in downloader.calls
    assert "download_video" not in downloader.calls
    assert extract_calls == []
    # Normalization still runs on the downloaded .mp3 before Whisper.
    assert normalize_calls == ["audio.mp3"]
    audio = result.metadata["audio"]
    assert audio["status"] == "ok"
    assert audio["source"] == "yt-dlp"
    assert audio["duration_seconds"] == 99.3
    assert audio["video_duration_seconds"] == 99
    assert audio.get("reason") is None
    assert result.transcript == "spoken words"
    assert list(capture_paths[0].iterdir()) == []


def test_normalize_audio_converts_existing_mp3_to_16khz_mono(tmp_path, monkeypatch):
    """An .mp3 at 44.1 kHz stereo is re-encoded explicitly (no shell)."""
    import subprocess

    from app.services import video as video_module

    source = tmp_path / "audio.mp3"
    source.write_bytes(AUDIO_PAYLOAD)
    monkeypatch.setattr(video_module, "_probe_audio_format", lambda path: (44100, 2))

    calls: list[tuple] = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        Path(args[-1]).write_bytes(b"ID3" + b"\x00" * 1024)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(video_module.subprocess, "run", fake_run)
    result = video_module._normalize_audio(source, tmp_path)

    assert result == tmp_path / "normalized.mp3"
    assert result.is_file()
    assert result.parent == tmp_path
    args, kwargs = calls[0]
    assert args[0] == "ffmpeg"
    assert str(source) in args
    assert str(result) in args
    assert "-vn" in args
    assert args[args.index("-ar") + 1] == "16000"
    assert args[args.index("-ac") + 1] == "1"
    assert args[args.index("-b:a") + 1] == "128k"
    assert kwargs.get("shell") in (None, False)
    assert kwargs.get("timeout")

    # Already 16 kHz mono: kept as-is, ffmpeg is not called at all.
    calls.clear()
    monkeypatch.setattr(video_module, "_probe_audio_format", lambda path: (16000, 1))
    assert video_module._normalize_audio(source, tmp_path) == source
    assert calls == []


def test_normalize_audio_keeps_original_when_ffmpeg_fails(tmp_path, monkeypatch):
    import subprocess

    from app.services import video as video_module

    source = tmp_path / "audio.mp3"
    source.write_bytes(AUDIO_PAYLOAD)
    monkeypatch.setattr(video_module, "_probe_audio_format", lambda path: (48000, 2))

    def failing_run(args, **kwargs):
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(video_module.subprocess, "run", failing_run)
    assert video_module._normalize_audio(source, tmp_path) == source
    assert not (tmp_path / "normalized.mp3").exists()


@pytest.mark.asyncio
async def test_pipeline_sends_normalized_mp3_to_whisper(capture_paths, monkeypatch):
    """Even when the download already is .mp3, Whisper gets the normalized file."""
    from app.services import video as video_module
    from app.services.video import VideoPipeline

    normalized_payload = b"ID3" + b"\x02" * (4 * 1024)
    normalize_calls: list[str] = []

    def fake_normalize(path: Path, workdir: Path) -> Path:
        assert Path(path).suffix == ".mp3"  # source already is an mp3
        normalize_calls.append(Path(path).name)
        target = Path(workdir) / "normalized.mp3"
        target.write_bytes(normalized_payload)
        return target

    durations = {"audio.mp3": (99.3, True), "normalized.mp3": (99.3, True)}
    monkeypatch.setattr(video_module, "_normalize_audio", fake_normalize)
    monkeypatch.setattr(
        video_module, "_probe_audio", lambda path: durations.get(Path(path).name, (99.3, True))
    )

    info = {"title": "Клип", "duration": 99, "uploader": "author"}
    downloader = FakeDownloader(info=info, video_payload=b"\x00\x00\x00 ftypmp42")
    router = FakeRouter()
    pipeline = VideoPipeline(router, downloader=downloader, temp_dir=capture_paths[0])
    result = await pipeline.run(VIDEO_URL)

    assert normalize_calls == ["audio.mp3"]
    assert "download_video" not in downloader.calls
    assert router.calls[0] == ("audio", normalized_payload)
    audio = result.metadata["audio"]
    assert audio["extension"] == ".mp3"
    assert audio["mime_type"] == "audio/mpeg"
    assert audio["bytes"] == len(normalized_payload)
    assert audio["duration_seconds"] == 99.3
    assert audio["video_duration_seconds"] == 99
    assert result.transcript == "spoken words"
    assert list(capture_paths[0].iterdir()) == []


# ---------------------------------------------------------------------------
# Clean video card: list summary, generic title replacement, no bare URL
# in summary/description/content (prod TikTok #7723288837308370215 case).
# ---------------------------------------------------------------------------
def test_summary_text_helper_handles_string_list_and_url():
    from app.services.video import _summary_text

    # Plain string stays as-is (existing cards/tests rely on this).
    assert _summary_text("Главная мысль видео") == "Главная мысль видео"
    # JSON-array summary: at most four compact bullets, blanks skipped,
    # pre-existing markers are not doubled.
    assert _summary_text(
        [" Первая мысль ", "", "• Вторая мысль.", "- Третья мысль.", "Четвёртая.", "Пятая лишняя."]
    ) == "• Первая мысль\n• Вторая мысль.\n• Третья мысль.\n• Четвёртая."
    assert _summary_text("• Раз\n• Два\n• Три\n• Четыре\n• Пять") == (
        "• Раз\n• Два\n• Три\n• Четыре"
    )
    # A bare URL is never a summary.
    assert _summary_text(VIDEO_URL) == ""
    assert _summary_text([VIDEO_URL, "  "]) == ""
    assert _summary_text(None) == ""
    assert _summary_text(123) == ""


def test_generic_video_title_and_truncation_helpers():
    from app.services.video import _is_generic_video_title, _truncate_video_title

    for title in (
        "",
        "   ",
        VIDEO_URL,
        "TikTok video #7723288837308370215",
        "TikTok video #123",
        "Instagram video #987654321",
        "Instagram post",
        "YouTube video #42",
        "tiktok video",
        "#7723288837308370215",
        "Видео",
        "Video by dimbogdano",
        "Reel by @some.user",
        "Post by some-user_1",
        "Clip by @x.y_z-1",
        "video by USER",
    ):
        assert _is_generic_video_title(title) is True, title

    for title in (
        "Настоящий заголовок видео о пасте",
        "TikTok video: как приготовить пасту дома",
        "Instagram reel про утреннюю зарядку за пять минут",
        "Video by the river at sunset",
        "Clip by popular demand: как собрать полку",
    ):
        assert _is_generic_video_title(title) is False, title

    long_text = (
        "Это очень длинное описание видео о том, как приготовить пасту дома "
        "быстро и вкусно без лишних продуктов и сложных шагов на каждый день."
    )
    truncated = _truncate_video_title(long_text)
    assert len(truncated) <= 120
    assert truncated.endswith("…")
    assert long_text.startswith(truncated[:-1])

    with_sentence = "Первое предложение про вкусную домашнюю пасту готово. " + (
        "Второе предложение "
    ) * 12
    cut = _truncate_video_title(with_sentence)
    assert len(cut) <= 120
    assert cut == "Первое предложение про вкусную домашнюю пасту готово."


@pytest.mark.asyncio
async def test_summary_list_becomes_bullets_and_never_falls_back_to_url(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL, "text": VIDEO_URL})
    info = {"title": "Полезный клип", "description": "", "duration": 42, "uploader": "author"}
    router = FakeRouter(
        summary={
            "description": "Короткое описание видео.",
            "summary": [" Первая мысль ", "", "Вторая мысль.", "Третья мысль.", "Четвёртая."],
            "tags": ["учёба"],
        }
    )
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router,
            settings=Settings(),
            temp_dir=capture_paths[0],
            downloader=FakeDownloader(info=info),
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.summary == "• Первая мысль\n• Вторая мысль.\n• Третья мысль.\n• Четвёртая."
    assert VIDEO_URL not in entry.summary
    assert entry.metadata_json["summary"] == entry.summary
    assert entry.metadata_json["description"] == "Короткое описание видео."
    assert VIDEO_URL not in entry.content


@pytest.mark.asyncio
async def test_generic_tiktok_title_is_replaced_by_short_description(database, capture_paths):
    tiktok_url = "https://www.tiktok.com/@user/video/7723288837308370215"
    capture_id = await create_capture(database, {"url": tiktok_url})
    info = {
        "title": "TikTok video #7723288837308370215",
        "description": "Авторское описание про пасту",
        "duration": 42,
        "uploader": "author",
    }
    router = FakeRouter(
        summary={
            "description": (
                "Это очень длинное описание видео о том, как приготовить пасту дома "
                "быстро и вкусно без лишних продуктов и сложных шагов на каждый день."
            ),
            "summary": ["Сварить пасту.", "Сделать соус."],
            "tags": ["паста"],
        }
    )
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router,
            settings=Settings(),
            temp_dir=capture_paths[0],
            downloader=FakeDownloader(info=info),
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.title != "TikTok video #7723288837308370215"
    assert len(entry.title) <= 120
    assert entry.title.startswith("Это очень длинное описание видео о том")
    assert entry.title.endswith("…")
    assert entry.summary == "• Сварить пасту.\n• Сделать соус."


@pytest.mark.asyncio
async def test_real_youtube_title_is_not_overwritten(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    info = {
        "title": "Настоящий заголовок видео о пасте",
        "description": "Описание автора",
        "duration": 42,
        "uploader": "author",
    }
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            FakeRouter(),
            settings=Settings(),
            temp_dir=capture_paths[0],
            downloader=FakeDownloader(info=info),
        ),
    )
    entry = await entry_for(database, capture_id)
    assert entry.title == "Настоящий заголовок видео о пасте"


@pytest.mark.asyncio
async def test_text_hint_single_url_never_becomes_summary_or_description(database, capture_paths):
    capture_id = await create_capture(database, {"url": VIDEO_URL, "text": VIDEO_URL})
    info = {"title": "Полезный клип", "description": "", "duration": 42, "uploader": "author"}
    router = FakeRouter(
        summary={"description": VIDEO_URL, "summary": VIDEO_URL, "tags": []}
    )
    await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router,
            settings=Settings(),
            temp_dir=capture_paths[0],
            downloader=FakeDownloader(info=info),
        ),
    )
    entry = await entry_for(database, capture_id)
    assert VIDEO_URL not in entry.summary
    assert entry.summary == "spoken words"  # transcript fallback, not the link
    assert entry.metadata_json["description"] != VIDEO_URL
    assert VIDEO_URL not in (entry.metadata_json["description"] or "")
    assert VIDEO_URL not in entry.content


@pytest.mark.asyncio
async def test_video_content_has_no_duplicate_url_and_keeps_user_note(database, capture_paths):
    # Link alone: content is only the clean transcript.
    only_url_id = await create_capture(database, {"url": VIDEO_URL, "text": VIDEO_URL})
    await process(
        database,
        only_url_id,
        VideoCaptureProcessor(
            FakeRouter(),
            settings=Settings(),
            temp_dir=capture_paths[0],
            downloader=FakeDownloader(),
        ),
    )
    only_url_entry = await entry_for(database, only_url_id)
    assert only_url_entry.content == "spoken words"
    assert only_url_entry.metadata_json["transcript"] == "spoken words"

    # Link + user note: the bare URL is removed, the note stays ahead of
    # the transcript, and metadata["transcript"] is preserved unchanged.
    note_id = await create_capture(
        database,
        {"url": VIDEO_URL, "text": f"{VIDEO_URL}\n\nМой комментарий к видео"},
    )
    await process(
        database,
        note_id,
        VideoCaptureProcessor(
            FakeRouter(),
            settings=Settings(),
            temp_dir=capture_paths[0],
            downloader=FakeDownloader(),
        ),
    )
    note_entry = await entry_for(database, note_id)
    assert VIDEO_URL not in (note_entry.content or "")
    assert note_entry.content == "Мой комментарий к видео\n\nspoken words"
    assert note_entry.metadata_json["transcript"] == "spoken words"


# ---------------------------------------------------------------------------
# Instagram "Video by <user>" service titles, disabled comments,
# yt-dlp cookies file and the YouTube oEmbed fallback.
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_instagram_service_title_is_replaced_by_short_description(
    database, capture_paths
):
    for service_title in ("Video by dimbogdano", "Reel by @some.user"):
        capture_id = await create_capture(
            database, {"url": "https://www.instagram.com/reel/Cabc123/"}
        )
        info = {
            "title": service_title,
            "description": "Авторское описание",
            "duration": 30,
            "uploader": "dimbogdano",
        }
        router = FakeRouter(
            summary={
                "description": "Короткое описание про утреннюю зарядку.",
                "summary": ["Сделать зарядку утром."],
                "tags": ["зарядка"],
            }
        )
        await process(
            database,
            capture_id,
            VideoCaptureProcessor(
                router,
                settings=Settings(),
                temp_dir=capture_paths[0],
                downloader=FakeDownloader(info=info),
            ),
        )
        entry = await entry_for(database, capture_id)
        assert entry.title == "Короткое описание про утреннюю зарядку.", service_title


@pytest.mark.asyncio
async def test_comments_disabled_by_default_never_calls_downloader(database, capture_paths):
    assert Settings().video_comments_enabled is False
    capture_id = await create_capture(database, {"url": VIDEO_URL})
    router = FakeRouter()
    downloader = FakeDownloader(comments=[{"author": "a", "text": "круто", "like_count": 3}])
    result = await process(
        database,
        capture_id,
        VideoCaptureProcessor(
            router, settings=Settings(), temp_dir=capture_paths[0], downloader=downloader
        ),
    )
    assert "comments" not in downloader.calls
    assert result["comments_status"] == "disabled"
    entry = await entry_for(database, capture_id)
    assert entry.metadata_json["comments"] == []
    assert entry.metadata_json["comments_status"] == "disabled"
    # Disabled comments are not mixed into the summary prompt either.
    prompt = next(call[1] for call in router.calls if call[0] == "text")
    assert "круто" not in prompt


def test_ytdlp_cookies_file_only_passed_when_file_exists(tmp_path):
    from app.core.config import Settings as _Settings
    from app.services.video import YtDlpDownloader

    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\nsecret-cookie-content\n", encoding="utf-8")

    options = YtDlpDownloader(cookies_file=str(cookies))._opts(skip_download=True)
    assert options["cookiefile"] == str(cookies)
    assert "secret-cookie-content" not in str(options)

    missing = YtDlpDownloader(cookies_file=str(tmp_path / "missing.txt"))._opts(
        skip_download=True
    )
    assert "cookiefile" not in missing
    assert "cookiefile" not in YtDlpDownloader()._opts(skip_download=True)
    assert "cookiefile" not in YtDlpDownloader(cookies_file="")._opts(skip_download=True)

    # The configured path itself is masked in logs.
    from app.core.config import get_secret_values as _values
    from app.core.logging import mask_secrets

    settings = _Settings(ytdlp_cookies_file=str(cookies))
    assert str(cookies) in _values(settings)
    assert str(cookies) not in mask_secrets(f"failed reading {cookies}", _values(settings))


@pytest.mark.asyncio
async def test_youtube_oembed_fallback_supplies_title_and_author_on_bot_wall(
    database, capture_paths, tmp_path, caplog
):
    import logging

    cookies = tmp_path / "cookies.txt"
    cookies.write_text("secret-cookie-content\n", encoding="utf-8")
    shorts_url = "https://www.youtube.com/shorts/abc123"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "www.youtube.com"
        assert request.url.path == "/oembed"
        assert request.url.params["format"] == "json"
        assert request.url.params["url"] == shorts_url
        return httpx.Response(
            200,
            json={
                "title": "Настоящий заголовок Shorts",
                "author_name": "Канал автора",
                "type": "video",
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    capture_id = await create_capture(database, {"url": shorts_url})
    downloader = FakeDownloader(
        metadata_error=RuntimeError(
            f"Sign in to confirm you're not a bot (cookiefile {cookies})"
        )
    )
    caplog.set_level(logging.WARNING, logger="app.services.video")
    try:
        result = await process(
            database,
            capture_id,
            VideoCaptureProcessor(
                FakeRouter(),
                settings=Settings(ytdlp_cookies_file=str(cookies)),
                temp_dir=capture_paths[0],
                downloader=downloader,
                http_client=http,
            ),
        )
    finally:
        await http.aclose()
    assert result["enrichment_status"] == "failed"
    entry = await entry_for(database, capture_id)
    assert entry.title == "Настоящий заголовок Shorts"
    metadata = entry.metadata_json
    assert metadata["enrichment_status"] == "failed"
    assert metadata["author_name"] == "Канал автора"
    assert metadata["uploader"] == "Канал автора"
    assert metadata["comments"] == []
    assert metadata["comments_status"] == "disabled"
    assert "not a bot" in metadata["enrichment_error"]
    # The cookies path/content never reach metadata, errors or logs.
    stored = json.dumps(metadata, ensure_ascii=False)
    assert str(cookies) not in stored
    assert "secret-cookie-content" not in stored
    assert str(cookies) not in caplog.text
    assert list(capture_paths[0].iterdir()) == []
