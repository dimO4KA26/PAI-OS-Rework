"""Tests for video URL detection in the /quick capture API endpoint."""
from __future__ import annotations

import hashlib

import httpx
import pytest

import app.config
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.models import CaptureStatus, Device
from app.db.repositories.captures import CaptureRepository
from app.db.repositories.users import UserRepository
from app.main import app as fastapi_app

TEST_USER_ID = 5001
TEST_TOKEN = "test-device-token-video-5001"


def make_auth_header(token: str = TEST_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def video_quick_env(tmp_path):
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH
    original_capture_dir = settings.CAPTURE_STORAGE_DIR
    original_backup = settings.BACKUP_DIR
    original_temp = settings.TEMP_ASSET_DIR

    settings.DATABASE_PATH = tmp_path / "video_quick.db"
    settings.CAPTURE_STORAGE_DIR = tmp_path / "captures"
    settings.BACKUP_DIR = tmp_path / "backups"
    settings.TEMP_ASSET_DIR = tmp_path / "tmp"

    await init_db()

    factory = get_session_factory()
    async with factory() as session:
        user = await UserRepository(session).get_or_create_user(TEST_USER_ID, timezone="Europe/Chisinau")
        user_id = user.id
        token_hash = hashlib.sha256(TEST_TOKEN.encode()).hexdigest()
        device = Device(
            user_id=user_id,
            name="Test iPhone",
            token_hash=token_hash,
            token_prefix=token_hash[:8],
            is_active=True,
        )
        session.add(device)
        await session.commit()

    fastapi_app.dependency_overrides.clear()
    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    fastapi_app.dependency_overrides.clear()
    await close_db()
    settings.DATABASE_PATH = original_db
    settings.CAPTURE_STORAGE_DIR = original_capture_dir
    settings.BACKUP_DIR = original_backup
    settings.TEMP_ASSET_DIR = original_temp


class TestQuickCaptureVideoRouting:
    """Text captures with video URLs route to the video pipeline."""

    async def test_text_with_youtube_url_becomes_video_source(self, video_quick_env):
        resp = await video_quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "Watch this https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "video"
        assert data["status"] == "pending"
        assert data["is_new"] is True

        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(data["uuid"])
            assert capture is not None
            assert capture.source == "video"
            assert capture.video_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            assert capture.video_platform == "youtube"
            assert capture.video_external_id == "dQw4w9WgXcQ"
            assert capture.text_content == "Watch this https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    async def test_plain_text_stays_text_source(self, video_quick_env):
        resp = await video_quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "Buy milk tomorrow"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "text"

    async def test_text_with_tiktok_url(self, video_quick_env):
        resp = await video_quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "https://www.tiktok.com/@user/video/1234567890 funny"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "video"

        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(data["uuid"])
            assert capture.video_platform == "tiktok"
            assert capture.video_external_id == "1234567890"

    async def test_text_with_unsupported_url_stays_text(self, video_quick_env):
        resp = await video_quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "Read https://example.com/article"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "text"

    async def test_ssrf_url_stays_text_and_not_video(self, video_quick_env):
        resp = await video_quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "Internal http://127.0.0.1/secret link"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "text"

    async def test_quick_same_video_url_new_uuid_does_not_crash(self, video_quick_env):
        """Повторная отправка той же видео-ссылки с новым client_uuid → 200, нет IntegrityError."""
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

        resp1 = await video_quick_env.post(
            "/api/v1/captures/quick",
            data={"text": f"Watch {url}"},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200, resp1.text
        data1 = resp1.json()
        assert data1["source"] == "video"
        assert data1["is_new"] is True

        # Новый client_uuid, тот же URL → не должен падать с IntegrityError.
        resp2 = await video_quick_env.post(
            "/api/v1/captures/quick",
            data={"text": f"Watch {url}", "client_uuid": "00000000-0000-0000-0000-000000000002"},
            headers={"Authorization": "Bearer test-device-token-video-5001"},
        )
        assert resp2.status_code == 200, resp2.text
        data2 = resp2.json()
        assert data2["source"] == "video"
        assert data2["is_new"] is False
        assert data2["id"] == data1["id"]  # та же capture
