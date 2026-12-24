"""Tests for video capture ownership: text worker must skip video captures,
retry must route video captures back to the video pipeline."""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

import app.config
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.models import Capture, CaptureSource, CaptureStatus, Entry
from app.db.repositories.users import UserRepository
from app.services.capture_processing import CaptureProcessingService
from app.workers.capture_worker import CaptureWorker
from app.workers.video_worker import VIDEO_PENDING_STATUSES

TEST_USER_ID = 9101


@pytest.fixture
async def video_worker_env(tmp_path):
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH
    original_capture_dir = settings.CAPTURE_STORAGE_DIR
    original_backup = settings.BACKUP_DIR
    original_temp = settings.TEMP_ASSET_DIR

    settings.DATABASE_PATH = tmp_path / "worker.db"
    settings.CAPTURE_STORAGE_DIR = tmp_path / "captures"
    settings.BACKUP_DIR = tmp_path / "backups"
    settings.TEMP_ASSET_DIR = tmp_path / "tmp"

    await init_db()
    factory = get_session_factory()
    async with factory() as session:
        user = await UserRepository(session).get_or_create_user(TEST_USER_ID, timezone="Europe/Chisinau")
        text_cap = Capture(
            user_id=user.id,
            uuid="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            source=CaptureSource.TEXT.value,
            status=CaptureStatus.PENDING.value,
            captured_at=utcnow(),
            received_at=utcnow(),
            text_content="Buy milk",
        )
        video_cap = Capture(
            user_id=user.id,
            uuid="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
            source=CaptureSource.VIDEO.value,
            status=CaptureStatus.PENDING.value,
            captured_at=utcnow(),
            received_at=utcnow(),
            text_content="https://vt.tiktok.com/ZSGtest/",
            video_url="https://vt.tiktok.com/ZSGtest/",
            video_platform="tiktok",
        )
        session.add_all([text_cap, video_cap])
        await session.commit()
        await session.refresh(text_cap)
        await session.refresh(video_cap)

    yield {
        "factory": factory,
        "settings": settings,
        "user_id": user.id,
        "text_capture_id": text_cap.id,
        "video_capture_id": video_cap.id,
    }

    await close_db()
    settings.DATABASE_PATH = original_db
    settings.CAPTURE_STORAGE_DIR = original_capture_dir
    settings.BACKUP_DIR = original_backup
    settings.TEMP_ASSET_DIR = original_temp


class TestVideoOwnership:
    async def test_video_worker_includes_retrying_status(self):
        assert CaptureStatus.VIDEO_RETRYING.value in VIDEO_PENDING_STATUSES

    async def test_capture_worker_skips_video_captures(self, video_worker_env):
        processed: list[int] = []

        class FakeService:
            def __init__(self, session):
                self.session = session

            async def process_capture(self, capture_id: int):
                processed.append(capture_id)

        worker = CaptureWorker()
        worker._running = True
        with patch("app.workers.capture_worker.CaptureProcessingService", FakeService):
            await worker._process_batch()

        assert processed == [video_worker_env["text_capture_id"]]
        assert video_worker_env["video_capture_id"] not in processed

    async def test_text_pipeline_never_processes_video_capture(self, video_worker_env):
        factory = video_worker_env["factory"]
        video_id = video_worker_env["video_capture_id"]

        async with factory() as session:
            service = CaptureProcessingService(session)
            result = await service.process_capture(video_id)
            await session.commit()

            assert result.status == CaptureStatus.PENDING.value
            entries = (await session.execute(select(Entry))).scalars().all()
            assert entries == []

    async def test_retry_routes_video_capture_to_video_retrying(self, video_worker_env):
        factory = video_worker_env["factory"]
        video_id = video_worker_env["video_capture_id"]

        async with factory() as session:
            cap = await session.get(Capture, video_id)
            cap.status = CaptureStatus.FAILED.value
            cap.error_message = "[extraction_failure] boom"
            cap.retry_count = 5
            await session.commit()

        async with factory() as session:
            service = CaptureProcessingService(session)
            with patch.object(
                CaptureProcessingService, "process_capture", new=AsyncMock()
            ) as process_mock:
                result = await service.retry_capture(video_id)
            await session.commit()

        assert result.status == CaptureStatus.VIDEO_RETRYING.value
        assert result.error_message is None
        assert result.retry_count == 0
        process_mock.assert_not_awaited()

        async with factory() as session:
            entries = (await session.execute(select(Entry))).scalars().all()
            assert entries == []
