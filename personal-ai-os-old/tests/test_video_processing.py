"""Tests for the video link processing pipeline with mocked yt-dlp and AI."""
from __future__ import annotations

from contextlib import ExitStack
from html import escape
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

import app.config
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.models import Capture, CaptureSource, CaptureStatus, Entry
from app.db.repositories.captures import (
    CaptureEntityLinkRepository,
    CaptureRepository,
)
from app.db.repositories.entries import EntryRepository
from app.db.repositories.users import UserRepository
from app.services.action_log import ActionLogService
from app.services.entries import EntriesService
from app.services.video_processing import VideoProcessingService

TEST_USER_ID = 9001


@pytest.fixture
async def video_db_env(tmp_path):
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH
    original_capture_dir = settings.CAPTURE_STORAGE_DIR
    original_backup = settings.BACKUP_DIR
    original_temp = settings.TEMP_ASSET_DIR
    original_thumb_dir = settings.VIDEO_THUMBNAIL_DIR
    original_public_url = settings.PUBLIC_URL

    settings.DATABASE_PATH = tmp_path / "video.db"
    settings.CAPTURE_STORAGE_DIR = tmp_path / "captures"
    settings.BACKUP_DIR = tmp_path / "backups"
    settings.TEMP_ASSET_DIR = tmp_path / "tmp"
    settings.VIDEO_THUMBNAIL_DIR = tmp_path / "thumbnails"
    settings.PUBLIC_URL = ""

    await init_db()

    factory = get_session_factory()
    async with factory() as session:
        user = await UserRepository(session).get_or_create_user(TEST_USER_ID, timezone="Europe/Chisinau")
        capture = Capture(
            user_id=user.id,
            uuid="11111111-1111-1111-1111-111111111111",
            source=CaptureSource.VIDEO.value,
            status=CaptureStatus.PENDING.value,
            captured_at=utcnow(),
            video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        session.add(capture)
        await session.commit()
        await session.refresh(capture)

    yield {
        "settings": settings,
        "capture_id": capture.id,
        "capture_uuid": capture.uuid,
        "tmp_path": tmp_path,
        "factory": factory,
    }

    await close_db()
    settings.DATABASE_PATH = original_db
    settings.CAPTURE_STORAGE_DIR = original_capture_dir
    settings.BACKUP_DIR = original_backup
    settings.TEMP_ASSET_DIR = original_temp
    settings.VIDEO_THUMBNAIL_DIR = original_thumb_dir
    settings.PUBLIC_URL = original_public_url


class TestVideoProcessingPipeline:
    """End-to-end pipeline stages with mocked external deps."""

    async def _make_service(self, session, settings):
        service = VideoProcessingService(session)
        return service

    @pytest.mark.asyncio
    async def test_full_pipeline_creates_entry(self, video_db_env, tmp_path):
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]
        settings = video_db_env["settings"]

        # Create a real (tiny) mp3 file so prepare_audio_for_transcription finds it.
        audio_file = tmp_path / "captures" / "2026" / "12" / "uuid.audio"
        audio_file.parent.mkdir(parents=True, exist_ok=True)
        audio_file.write_bytes(b"\x00\x00\x00\x00")

        extraction = SimpleNamespace(
            success=True,
            platform="youtube",
            external_id="dQw4w9WgXcQ",
            title="Test Video",
            duration_seconds=210,
            thumbnail_url="https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        )

        thumb_path = tmp_path / "thumbnails" / "11111111-1111-1111-1111-111111111111.jpg"
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        thumb_path.write_bytes(b"\xff\xd8\xff\xd9")

        with patch(
            "app.services.video_processing.extract_video_info", new=AsyncMock(return_value=extraction)
        ), patch(
            "app.services.video_processing.download_thumbnail",
            new=AsyncMock(return_value=thumb_path),
        ), patch(
            "app.services.video_extraction.download_audio",
            new=AsyncMock(return_value={"path": str(audio_file), "size": 1000}),
        ), patch(
            "app.services.video_processing.prepare_audio_for_transcription",
            new=AsyncMock(
                return_value=SimpleNamespace(
                    chunks=[
                        SimpleNamespace(index=0, start_seconds=0.0, end_seconds=5.0, path=audio_file)
                    ],
                    temp_dir=tmp_path / "tmp",
                )
            ),
        ), patch(
            "app.services.video_processing.VideoProcessingService._transcribe_chunks",
            new=AsyncMock(return_value=[{"index": 0, "text": "This is a transcript.", "provider": "primary"}]),
        ), patch(
            "app.services.video_processing.merge_transcripts", return_value="This is a transcript."
        ), patch(
            "app.services.video_processing.VideoProcessingService._summarize_video",
            new=AsyncMock(return_value=("Short title", "A short summary.")),
        ), patch(
            "app.services.video_processing.cleanup_temp_dir",
        ):
            async with factory() as session:
                service = await self._make_service(session, settings)
                result = await service.process_video_capture(capture_id)

        assert result is not None
        assert result.status == CaptureStatus.COMPLETED.value
        assert result.ai_title == "Short title"
        assert result.ai_summary == "A short summary."
        assert result.full_transcript == "This is a transcript."
        assert result.video_platform == "youtube"
        assert result.video_external_id == "dQw4w9WgXcQ"

        async with factory() as session:
            from sqlalchemy import select

            stmt = select(Entry).where(Entry.type == "Video")
            entry = (await session.execute(stmt)).scalar_one_or_none()
            assert entry is not None
            assert entry.title == "Short title"
            assert entry.description == "A short summary."
            assert entry.source_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            assert entry.image_url == "/media/thumbnails/11111111-1111-1111-1111-111111111111.jpg"
            assert "video" in entry.tags_json

    @pytest.mark.asyncio
    async def test_unsupported_platform_rejected(self, video_db_env):
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]
        settings = video_db_env["settings"]

        async with factory() as session:
            cap = await session.get(Capture, capture_id)
            cap.video_url = "https://example.com/not-a-video"
            await session.commit()

        from app.services.video_extraction import ERROR_UNSUPPORTED_PLATFORM, VideoExtractionError

        with patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(
                side_effect=VideoExtractionError(ERROR_UNSUPPORTED_PLATFORM, "unsupported url")
            ),
        ):
            async with factory() as session:
                service = await self._make_service(session, settings)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.VIDEO_REJECTED.value
        assert "unsupported_platform" in result.error_message

    @pytest.mark.asyncio
    async def test_ssrf_url_rejected(self, video_db_env):
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]
        settings = video_db_env["settings"]

        async with factory() as session:
            cap = await session.get(Capture, capture_id)
            cap.video_url = "http://127.0.0.1/secret"
            await session.commit()

        from app.services.video_extraction import ERROR_SSRF_BLOCKED, VideoExtractionError

        with patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(
                side_effect=VideoExtractionError(ERROR_SSRF_BLOCKED, "Unsafe or unsupported video URL")
            ),
        ):
            async with factory() as session:
                service = await self._make_service(session, settings)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.VIDEO_REJECTED.value


class TestVideoRetryAndThumbnails:
    """Retry/resume behaviour and local thumbnail handling."""

    @pytest.mark.asyncio
    async def test_retry_resumes_from_transcribe_stage_without_redownload(
        self, video_db_env, tmp_path
    ):
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]
        capture_uuid = video_db_env["capture_uuid"]

        audio_file = tmp_path / "captures" / "2026" / "12" / f"{capture_uuid}.audio.mp3"
        audio_file.parent.mkdir(parents=True, exist_ok=True)
        audio_file.write_bytes(b"\x00\x00\x00\x00")

        async with factory() as session:
            cap = await session.get(Capture, capture_id)
            cap.status = CaptureStatus.VIDEO_RETRYING.value
            cap.video_platform = "tiktok"
            cap.video_external_id = "7715699132786068775"
            cap.video_title = "Original title"
            cap.thumbnail_url = "https://cdn.example/thumb.jpg"
            cap.original_path = f"2026/12/{capture_uuid}.audio.mp3"
            cap.retry_count = 1
            cap.error_message = "[resource_limit_exceeded] old error"
            await session.commit()

        extract_mock = AsyncMock(side_effect=AssertionError("extraction must not rerun"))
        download_mock = AsyncMock(side_effect=AssertionError("download must not rerun"))

        with patch(
            "app.services.video_processing.extract_video_info", new=extract_mock
        ), patch(
            "app.services.video_extraction.download_audio", new=download_mock
        ), patch(
            "app.services.video_processing.prepare_audio_for_transcription",
            new=AsyncMock(
                return_value=SimpleNamespace(
                    chunks=[
                        SimpleNamespace(index=0, start_seconds=0.0, end_seconds=5.0, path=audio_file)
                    ],
                    temp_dir=tmp_path / "tmp",
                )
            ),
        ), patch(
            "app.services.video_processing.VideoProcessingService._transcribe_chunks",
            new=AsyncMock(return_value=[{"index": 0, "text": "Говорим о разговорах.", "provider": "primary"}]),
        ), patch(
            "app.services.video_processing.merge_transcripts", return_value="Говорим о разговорах."
        ), patch(
            "app.services.video_processing.VideoProcessingService._summarize_video",
            new=AsyncMock(return_value=("Как вести беседу", "Короткая выжимка видео.")),
        ), patch(
            "app.services.video_processing.download_thumbnail",
            new=AsyncMock(return_value=None),
        ), patch("app.services.video_processing.cleanup_temp_dir"):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.COMPLETED.value
        assert result.full_transcript == "Говорим о разговорах."
        assert result.ai_title == "Как вести беседу"
        assert result.ai_summary == "Короткая выжимка видео."
        assert result.error_message is None
        assert extract_mock.await_count == 0
        assert download_mock.await_count == 0

        async with factory() as session:
            from sqlalchemy import select

            entry = (await session.execute(select(Entry).where(Entry.type == "Video"))).scalar_one_or_none()
            assert entry is not None
            assert entry.title == "Как вести беседу"
            assert entry.description == "Короткая выжимка видео."
            assert entry.image_url == "https://cdn.example/thumb.jpg"

    @pytest.mark.asyncio
    async def test_creating_stage_uses_local_thumbnail_when_present(self, video_db_env):
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]
        capture_uuid = video_db_env["capture_uuid"]

        async with factory() as session:
            cap = await session.get(Capture, capture_id)
            cap.status = CaptureStatus.VIDEO_SUMMARIZING.value
            cap.video_platform = "tiktok"
            cap.video_external_id = "7715699132786068775"
            cap.video_title = "Original title"
            cap.thumbnail_url = f"data/thumbnails/{capture_uuid}.jpg"
            cap.full_transcript = "Some transcript"
            cap.ai_title = "Short AI title"
            cap.ai_summary = "AI summary."
            await session.commit()

        async with factory() as session:
            service = VideoProcessingService(session)
            result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.COMPLETED.value
        async with factory() as session:
            from sqlalchemy import select

            entry = (await session.execute(select(Entry).where(Entry.type == "Video"))).scalar_one_or_none()
            assert entry is not None
            assert entry.image_url == f"/media/thumbnails/{capture_uuid}.jpg"
            assert entry.details_json["thumbnail_url"] == f"data/thumbnails/{capture_uuid}.jpg"

    @pytest.mark.asyncio
    async def test_creating_stage_downloads_remote_thumbnail_locally(self, video_db_env):
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]
        capture_uuid = video_db_env["capture_uuid"]
        remote_url = "https://p16.tiktokcdn-eu.com/thumb.jpg?x-expires=1"

        async with factory() as session:
            cap = await session.get(Capture, capture_id)
            cap.status = CaptureStatus.VIDEO_SUMMARIZING.value
            cap.video_platform = "tiktok"
            cap.video_external_id = "7715699132786068775"
            cap.video_title = "Original title"
            cap.thumbnail_url = remote_url
            cap.full_transcript = "Some transcript"
            cap.ai_title = "Short AI title"
            cap.ai_summary = "AI summary."
            await session.commit()

        thumb_download = AsyncMock(
            return_value=Path(f"data/thumbnails/{capture_uuid}.jpg")
        )
        with patch(
            "app.services.video_processing.download_thumbnail", new=thumb_download
        ):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.COMPLETED.value
        thumb_download.assert_awaited_once()
        assert thumb_download.await_args.args[0] == remote_url
        assert thumb_download.await_args.args[2] == f"{capture_uuid}.jpg"

        async with factory() as session:
            from sqlalchemy import select

            entry = (await session.execute(select(Entry).where(Entry.type == "Video"))).scalar_one_or_none()
            assert entry is not None
            assert entry.image_url == f"/media/thumbnails/{capture_uuid}.jpg"
            assert entry.details_json["thumbnail_url"] == str(
                Path(f"data/thumbnails/{capture_uuid}.jpg")
            )

    @pytest.mark.asyncio
    async def test_creating_stage_keeps_remote_url_when_thumbnail_download_fails(self, video_db_env):
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]
        remote_url = "https://p16.tiktokcdn-eu.com/thumb.jpg"

        async with factory() as session:
            cap = await session.get(Capture, capture_id)
            cap.status = CaptureStatus.VIDEO_SUMMARIZING.value
            cap.video_title = "Original title"
            cap.thumbnail_url = remote_url
            cap.full_transcript = "Some transcript"
            cap.ai_title = "Short AI title"
            cap.ai_summary = "AI summary."
            await session.commit()

        with patch(
            "app.services.video_processing.download_thumbnail",
            new=AsyncMock(return_value=None),
        ):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.COMPLETED.value
        async with factory() as session:
            from sqlalchemy import select

            entry = (await session.execute(select(Entry).where(Entry.type == "Video"))).scalar_one_or_none()
            assert entry is not None
            assert entry.image_url == remote_url
            assert entry.details_json["thumbnail_url"] == remote_url

    @pytest.mark.asyncio
    async def test_summarize_parses_fenced_json(self, video_db_env):
        factory = video_db_env["factory"]
        async with factory() as session:
            service = VideoProcessingService(session)
            capture = Capture(
                user_id=1,
                uuid="22222222-2222-2222-2222-222222222222",
                source=CaptureSource.VIDEO.value,
                status=CaptureStatus.VIDEO_TRANSCRIBING.value,
                captured_at=utcnow(),
                video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                video_title="Fallback title",
                full_transcript="Текст транскрипции",
            )
            fake_provider = SimpleNamespace(
                chat_completion=AsyncMock(
                    return_value=SimpleNamespace(
                        content='```json\n{"title": "Умный заголовок", "summary": "Краткая выжимка."}\n```'
                    )
                )
            )
            service.primary_provider = fake_provider
            title, summary = await service._summarize_video(capture)

        assert title == "Умный заголовок"
        assert summary == "Краткая выжимка."

    def test_legacy_double_prefixed_audio_path_is_resolved(self, tmp_path, monkeypatch):
        from pathlib import Path

        from app.services.video_processing import _resolve_capture_audio_path

        monkeypatch.chdir(tmp_path)
        settings = app.config.get_settings()
        original_dir = settings.CAPTURE_STORAGE_DIR
        settings.CAPTURE_STORAGE_DIR = Path("data/captures")
        try:
            real = tmp_path / "data" / "captures" / "2026" / "12" / "abc.audio.mp3"
            real.parent.mkdir(parents=True, exist_ok=True)
            real.write_bytes(b"\x00")

            resolved = _resolve_capture_audio_path("data/captures/2026/12/abc.audio.mp3")
            assert resolved.resolve() == real.resolve()

            resolved_new = _resolve_capture_audio_path("2026/12/abc.audio.mp3")
            assert resolved_new.resolve() == real.resolve()
        finally:
            settings.CAPTURE_STORAGE_DIR = original_dir


class TestVideoNotifications:
    """Telegram notifications for video pipeline events (best-effort).

    The bot may be unavailable (tests/CLI); notifications must never break
    the pipeline and must not duplicate on resume/retry.
    """

    def _bot_mock(self):
        bot = SimpleNamespace(send_message=AsyncMock())
        return patch("app.bot.loader.get_bot", return_value=bot)

    @staticmethod
    def _sent_texts(bot_mock) -> list[str]:
        return [call.args[1] for call in bot_mock.return_value.send_message.await_args_list]

    def _full_pipeline_patches(self, tmp_path) -> ExitStack:
        """Standard mocks for a happy-path video pipeline run."""
        stack = ExitStack()
        audio_file = tmp_path / "captures" / "2026" / "12" / "uuid.audio"
        audio_file.parent.mkdir(parents=True, exist_ok=True)
        audio_file.write_bytes(b"\x00\x00\x00\x00")

        extraction = SimpleNamespace(
            success=True,
            platform="youtube",
            external_id="dQw4w9WgXcQ",
            title="Test Video",
            duration_seconds=210,
            thumbnail_url="https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
        )

        thumb_path = tmp_path / "thumbnails" / "11111111-1111-1111-1111-111111111111.jpg"
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        thumb_path.write_bytes(b"\xff\xd8\xff\xd9")

        stack.enter_context(
            patch("app.services.video_processing.extract_video_info", new=AsyncMock(return_value=extraction))
        )
        stack.enter_context(
            patch("app.services.video_processing.download_thumbnail", new=AsyncMock(return_value=thumb_path))
        )
        stack.enter_context(
            patch(
                "app.services.video_extraction.download_audio",
                new=AsyncMock(return_value={"path": str(audio_file), "size": 1000}),
            )
        )
        stack.enter_context(
            patch(
                "app.services.video_processing.prepare_audio_for_transcription",
                new=AsyncMock(
                    return_value=SimpleNamespace(
                        chunks=[
                            SimpleNamespace(index=0, start_seconds=0.0, end_seconds=5.0, path=audio_file)
                        ],
                        temp_dir=tmp_path / "tmp",
                    )
                ),
            )
        )
        stack.enter_context(
            patch(
                "app.services.video_processing.VideoProcessingService._transcribe_chunks",
                new=AsyncMock(return_value=[{"index": 0, "text": "This is a transcript.", "provider": "primary"}]),
            )
        )
        stack.enter_context(
            patch("app.services.video_processing.merge_transcripts", return_value="This is a transcript.")
        )
        stack.enter_context(
            patch(
                "app.services.video_processing.VideoProcessingService._summarize_video",
                new=AsyncMock(return_value=("Short title", "A short summary.")),
            )
        )
        stack.enter_context(patch("app.services.video_processing.cleanup_temp_dir"))
        return stack

    @pytest.mark.asyncio
    async def test_received_notification_sent_once_on_first_pending(self, video_db_env, tmp_path):
        """При первом заходе (pending, retry_count=0) ровно одно «получено»."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        with self._bot_mock() as bot_mock, self._full_pipeline_patches(tmp_path):
            async with factory() as session:
                service = VideoProcessingService(session)
                await service.process_video_capture(capture_id)

        texts = self._sent_texts(bot_mock)
        received = [t for t in texts if "🎬 Видео получено" in t]
        assert len(received) == 1
        assert escape("https://www.youtube.com/watch?v=dQw4w9WgXcQ") in received[0]

    @pytest.mark.asyncio
    async def test_ready_notification_on_completion(self, video_db_env, tmp_path):
        """После перехода в COMPLETED отправляется «готово» с заголовком карточки."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        with self._bot_mock() as bot_mock, self._full_pipeline_patches(tmp_path):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.COMPLETED.value
        texts = self._sent_texts(bot_mock)
        assert any("✅ Карточка готова: <b>Short title</b>" in t for t in texts)
        assert any("A short summary." in t for t in texts)
        assert any(
            "/media/thumbnails/11111111-1111-1111-1111-111111111111.jpg" in t for t in texts
        )

    @pytest.mark.asyncio
    async def test_error_notification_on_terminal_failure(self, video_db_env):
        """Терминальная ошибка (unsupported platform → video_rejected): «не обработано»."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        from app.services.video_extraction import ERROR_UNSUPPORTED_PLATFORM, VideoExtractionError

        with self._bot_mock() as bot_mock, patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(
                side_effect=VideoExtractionError(ERROR_UNSUPPORTED_PLATFORM, "unsupported url")
            ),
        ):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.VIDEO_REJECTED.value
        texts = self._sent_texts(bot_mock)
        assert any("⚠️ Видео не обработано: unsupported url" in t for t in texts)

    @pytest.mark.asyncio
    async def test_no_error_notification_on_intermediate_retrying(self, video_db_env):
        """Промежуточное video_retrying — без уведомления об ошибке."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        from app.services.video_extraction import ERROR_TRANSIENT, VideoExtractionError

        with self._bot_mock() as bot_mock, patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(side_effect=VideoExtractionError(ERROR_TRANSIENT, "network timeout")),
        ):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.VIDEO_RETRYING.value
        texts = self._sent_texts(bot_mock)
        assert not any("⚠️ Видео не обработано" in t for t in texts)
        # «Получено» при этом ушло (свежая pending-запись).
        assert any("🎬 Видео получено" in t for t in texts)

    @pytest.mark.asyncio
    async def test_send_message_failure_does_not_break_pipeline(self, video_db_env, tmp_path):
        """Если send_message бросает исключение, пайплайн всё равно завершается."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        bot = SimpleNamespace(send_message=AsyncMock(side_effect=RuntimeError("bot is down")))
        with patch("app.bot.loader.get_bot", return_value=bot), self._full_pipeline_patches(tmp_path):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.COMPLETED.value
        assert bot.send_message.await_count > 0

    @pytest.mark.asyncio
    async def test_no_received_notification_on_resume_from_retrying(self, video_db_env, tmp_path):
        """При resume capture в статусе video_retrying не шлём повторное «получено»."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]
        capture_uuid = video_db_env["capture_uuid"]

        audio_file = tmp_path / "captures" / "2026" / "12" / f"{capture_uuid}.audio.mp3"
        audio_file.parent.mkdir(parents=True, exist_ok=True)
        audio_file.write_bytes(b"\x00\x00\x00\x00")

        async with factory() as session:
            cap = await session.get(Capture, capture_id)
            cap.status = CaptureStatus.VIDEO_RETRYING.value
            cap.video_platform = "tiktok"
            cap.video_external_id = "7715699132786068775"
            cap.video_title = "Original title"
            cap.thumbnail_url = "https://cdn.example/thumb.jpg"
            cap.original_path = f"2026/12/{capture_uuid}.audio.mp3"
            cap.retry_count = 1
            cap.error_message = "[resource_limit_exceeded] old error"
            await session.commit()

        with self._bot_mock() as bot_mock, patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(side_effect=AssertionError("extraction must not rerun")),
        ), patch(
            "app.services.video_extraction.download_audio",
            new=AsyncMock(side_effect=AssertionError("download must not rerun")),
        ), patch(
            "app.services.video_processing.prepare_audio_for_transcription",
            new=AsyncMock(
                return_value=SimpleNamespace(
                    chunks=[
                        SimpleNamespace(index=0, start_seconds=0.0, end_seconds=5.0, path=audio_file)
                    ],
                    temp_dir=tmp_path / "tmp",
                )
            ),
        ), patch(
            "app.services.video_processing.VideoProcessingService._transcribe_chunks",
            new=AsyncMock(return_value=[{"index": 0, "text": "Говорим о разговорах.", "provider": "primary"}]),
        ), patch(
            "app.services.video_processing.merge_transcripts", return_value="Говорим о разговорах."
        ), patch(
            "app.services.video_processing.VideoProcessingService._summarize_video",
            new=AsyncMock(return_value=("Как вести беседу", "Короткая выжимка видео.")),
        ), patch(
            "app.services.video_processing.download_thumbnail", new=AsyncMock(return_value=None),
        ), patch("app.services.video_processing.cleanup_temp_dir"):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.COMPLETED.value
        texts = self._sent_texts(bot_mock)
        assert not any("🎬 Видео получено" in t for t in texts)

    @pytest.mark.asyncio
    async def test_error_notification_youtube_signin_russian_hint(self, video_db_env):
        """YouTube 'sign in to confirm' → русская подсказка, без длинного английского текста."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        from app.services.video_extraction import ERROR_VIDEO_UNAVAILABLE, VideoExtractionError

        raw_message = (
            "ERROR: [youtube] dQw4w9WgXcQ Sign in to confirm you're not a bot. "
            "Use --cookies or --cookies-from-browser."
        )

        with self._bot_mock() as bot_mock, patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(
                side_effect=VideoExtractionError(ERROR_VIDEO_UNAVAILABLE, raw_message)
            ),
        ):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.VIDEO_UNAVAILABLE.value
        # capture.error_message сохраняет полный английский текст.
        assert f"[{ERROR_VIDEO_UNAVAILABLE}]" in result.error_message
        assert raw_message in result.error_message
        # Уведомление содержит русскую подсказку.
        texts = self._sent_texts(bot_mock)
        assert any(
            "YouTube требует проверку входа — cookies не приняты или устарели" in t
            for t in texts
        )
        # И не содержит длинную английскую строку yt-dlp.
        assert not any("Sign in to confirm you're not a bot" in t for t in texts)

    @pytest.mark.asyncio
    async def test_error_notification_format_not_available_russian_hint(self, video_db_env):
        """'Requested format is not available' → русский текст о дорожке видео."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        from app.services.video_extraction import ERROR_VIDEO_UNAVAILABLE, VideoExtractionError

        raw_message = (
            "ERROR: [youtube] dQw4w9WgXcQ Requested format is not available. "
            "Only storyboard images remain."
        )

        with self._bot_mock() as bot_mock, patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(
                side_effect=VideoExtractionError(ERROR_VIDEO_UNAVAILABLE, raw_message)
            ),
        ):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.VIDEO_UNAVAILABLE.value
        assert f"[{ERROR_VIDEO_UNAVAILABLE}]" in result.error_message
        assert raw_message in result.error_message
        texts = self._sent_texts(bot_mock)
        assert any(
            "Не удалось получить дорожку видео (YouTube не отдал форматы)" in t
            for t in texts
        )
        assert not any("Requested format is not available" in t for t in texts)

    @pytest.mark.asyncio
    async def test_error_notification_auth_required_code_russian_hint(self, video_db_env):
        """Код ERROR_AUTH_REQUIRED → русская подсказка об авторизации."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        from app.services.video_extraction import ERROR_AUTH_REQUIRED, VideoExtractionError

        raw_message = "HTTP Error 403: Forbidden"

        with self._bot_mock() as bot_mock, patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(
                side_effect=VideoExtractionError(ERROR_AUTH_REQUIRED, raw_message)
            ),
        ):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.VIDEO_UNAVAILABLE.value
        assert f"[{ERROR_AUTH_REQUIRED}]" in result.error_message
        assert raw_message in result.error_message
        texts = self._sent_texts(bot_mock)
        assert any(
            "Нужна авторизацию на платформе — cookies устарели или не подходят" in t
            for t in texts
        )

    @pytest.mark.asyncio
    async def test_error_notification_unsupported_platform_unchanged(self, video_db_env):
        """ERROR_UNSUPPORTED_PLATFORM с 'unsupported url' — без изменений (существующий тест)."""
        factory = video_db_env["factory"]
        capture_id = video_db_env["capture_id"]

        from app.services.video_extraction import ERROR_UNSUPPORTED_PLATFORM, VideoExtractionError

        with self._bot_mock() as bot_mock, patch(
            "app.services.video_processing.extract_video_info",
            new=AsyncMock(
                side_effect=VideoExtractionError(ERROR_UNSUPPORTED_PLATFORM, "unsupported url")
            ),
        ):
            async with factory() as session:
                service = VideoProcessingService(session)
                result = await service.process_video_capture(capture_id)

        assert result.status == CaptureStatus.VIDEO_REJECTED.value
        texts = self._sent_texts(bot_mock)
        assert any("⚠️ Видео не обработано: unsupported url" in t for t in texts)
