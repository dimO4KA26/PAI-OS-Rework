"""Video pipeline: cloud AI, best-effort comments, slides, flags and temp cleanup."""

import json
from pathlib import Path

import httpx
import pytest

from app.ai import AIConfigurationError, AIResponse, AIRole
from app.core.config import Settings
from app.db import Capture, session_scope
from app.db.repositories import CaptureRepository, UserRepository
from app.services.captures import VideoCaptureProcessor

VIDEO_URL = "https://93.184.216.34/video.mp4"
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
    assert metadata["platform"] is None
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
