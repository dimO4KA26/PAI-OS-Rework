"""Tests for the quick capture endpoint (POST /api/v1/captures/quick)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest

import app.config
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.models import CaptureStatus, Device
from app.db.repositories.captures import CaptureRepository
from app.main import app as fastapi_app

TEST_USER_ID = 12345
TEST_TOKEN = "test-device-token-12345"


def make_auth_header(token: str = TEST_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def quick_env(tmp_path):
    """Set up test environment with temp DB and capture storage."""
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH
    original_capture_dir = settings.CAPTURE_STORAGE_DIR
    original_backup = settings.BACKUP_DIR
    original_temp = settings.TEMP_ASSET_DIR

    settings.DATABASE_PATH = tmp_path / "api.db"
    settings.CAPTURE_STORAGE_DIR = tmp_path / "captures"
    settings.BACKUP_DIR = tmp_path / "backups"
    settings.TEMP_ASSET_DIR = tmp_path / "tmp"

    await init_db()

    # Create test user and device
    factory = get_session_factory()
    async with factory() as session:
        from app.db.repositories.users import UserRepository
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


class TestQuickCaptureText:
    """Tests for text-only quick captures."""

    async def test_text_only_quick_capture(self, quick_env):
        """Text-only capture -> 200, source=text, status=pending, row exists."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "Buy milk tomorrow"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "text"
        assert data["status"] == "pending"
        assert data["is_new"] is True
        assert data["requeued"] is False
        assert "id" in data
        assert "uuid" in data

        # Verify row exists in DB
        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(data["uuid"])
            assert capture is not None
            assert capture.source == "text"
            assert capture.status == "pending"
            assert capture.text_content == "Buy milk tomorrow"

    async def test_text_capture_with_client_uuid(self, quick_env):
        """Providing client_uuid works and enables idempotency."""
        client_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        resp1 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "First capture", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert data1["uuid"] == client_uuid
        assert data1["is_new"] is True

        # Second request with same client_uuid -> requeued (non-terminal status)
        resp2 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "Updated text", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["uuid"] == client_uuid
        assert data2["is_new"] is False
        assert data2["requeued"] is True
        assert data2["status"] == "pending"

        # Verify text was updated
        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(client_uuid)
            assert capture.text_content == "Updated text"

    async def test_text_capture_idempotent_after_completed(self, quick_env):
        """If capture is completed, repeat with same client_uuid returns existing, not requeued."""
        client_uuid = "11111111-2222-3333-4444-555555555555"
        resp1 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "Will complete", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        capture_id = data1["id"]

        # Force status to completed
        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            await repo.update_status(capture_id, CaptureStatus.COMPLETED.value)

        # Repeat with same client_uuid
        resp2 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "Should be ignored", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["uuid"] == client_uuid
        assert data2["is_new"] is False
        assert data2["requeued"] is False
        assert data2["status"] == "completed"

        # Verify text was NOT updated
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(client_uuid)
            assert capture.text_content == "Will complete"
            assert capture.status == "completed"


class TestQuickCaptureVoice:
    """Tests for voice (file upload) quick captures."""

    async def test_voice_multipart_small_file(self, quick_env):
        """Voice with small fake bytes -> 200, source=voice, status=uploaded, file stored with correct sha256."""
        fake_audio = b"fake audio content for testing"
        expected_sha256 = hashlib.sha256(fake_audio).hexdigest()

        files = {"file": ("test.m4a", fake_audio, "audio/mp4")}
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"duration_seconds": "5.5"},
            files=files,
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "voice"
        assert data["status"] == "uploaded"
        assert data["is_new"] is True
        assert data["requeued"] is False

        # Verify row and file
        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(data["uuid"])
            assert capture is not None
            assert capture.source == "voice"
            assert capture.status == "uploaded"
            assert capture.original_sha256 == expected_sha256
            assert capture.original_size == len(fake_audio)
            assert capture.duration_seconds == 5.5
            assert capture.original_path is not None

            # Verify file exists on disk
            from app.config import get_settings
            abs_path = Path(get_settings().CAPTURE_STORAGE_DIR) / capture.original_path
            assert abs_path.exists(), f"File not found at {abs_path}"
            assert abs_path.read_bytes() == fake_audio

    async def test_voice_requeue_updates_file(self, quick_env):
        """Repeat voice capture with same client_uuid while non-terminal -> requeued, file replaced."""
        client_uuid = "22222222-3333-4444-5555-666666666666"
        fake_audio1 = b"first audio file"
        fake_audio2 = b"second audio file different content"

        files1 = {"file": ("test1.m4a", fake_audio1, "audio/mp4")}
        resp1 = await quick_env.post(
            "/api/v1/captures/quick",
            files=files1,
            data={"client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert data1["is_new"] is True

        files2 = {"file": ("test2.m4a", fake_audio2, "audio/mp4")}
        resp2 = await quick_env.post(
            "/api/v1/captures/quick",
            files=files2,
            data={"client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["uuid"] == client_uuid
        assert data2["is_new"] is False
        assert data2["requeued"] is True
        assert data2["status"] == "uploaded"

        # Verify file was replaced
        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(client_uuid)
            assert capture.original_sha256 == hashlib.sha256(fake_audio2).hexdigest()
            assert capture.original_size == len(fake_audio2)

    async def test_voice_idempotent_after_completed(self, quick_env):
        """Voice capture repeated after completed -> not requeued, file unchanged."""
        client_uuid = "33333333-4444-5555-6666-777777777777"
        fake_audio1 = b"original audio"
        fake_audio2 = b"new audio should be ignored"

        files1 = {"file": ("test1.m4a", fake_audio1, "audio/mp4")}
        resp1 = await quick_env.post(
            "/api/v1/captures/quick",
            files=files1,
            data={"client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        capture_id = data1["id"]

        # Force completed
        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            await repo.update_status(capture_id, CaptureStatus.COMPLETED.value)

        files2 = {"file": ("test2.m4a", fake_audio2, "audio/mp4")}
        resp2 = await quick_env.post(
            "/api/v1/captures/quick",
            files=files2,
            data={"client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["is_new"] is False
        assert data2["requeued"] is False
        assert data2["status"] == "completed"

        # Verify original file unchanged
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(client_uuid)
            assert capture.original_sha256 == hashlib.sha256(fake_audio1).hexdigest()


class TestQuickCaptureValidation:
    """Tests for validation and error responses."""

    async def test_neither_file_nor_text_returns_400(self, quick_env):
        """No file and no text -> 400."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={},
            headers=make_auth_header(),
        )
        assert resp.status_code == 400
        assert "file" in resp.json()["detail"].lower() or "text" in resp.json()["detail"].lower()

    async def test_missing_bearer_returns_401(self, quick_env):
        """Missing Authorization header -> 401."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "test"},
        )
        assert resp.status_code == 401

    async def test_invalid_bearer_returns_401(self, quick_env):
        """Invalid token -> 401."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "test"},
            headers={"Authorization": "Bearer invalid-token"},
        )
        assert resp.status_code == 401

    async def test_unsupported_mime_returns_415(self, quick_env):
        """Unsupported MIME type -> 415."""
        files = {"file": ("test.txt", b"not audio", "text/plain")}
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files=files,
            headers=make_auth_header(),
        )
        assert resp.status_code == 415
        assert "unsupported" in resp.json()["detail"].lower()

    async def test_application_octet_stream_treated_as_mp4(self, quick_env):
        """application/octet-stream -> treated as audio/mp4 (not 415)."""
        files = {"file": ("test.m4a", b"audio data", "application/octet-stream")}
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files=files,
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "voice"
        assert data["status"] == "uploaded"

    async def test_empty_file_returns_400(self, quick_env):
        """Empty file body -> 400."""
        files = {"file": ("empty.m4a", b"", "audio/mp4")}
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files=files,
            headers=make_auth_header(),
        )
        assert resp.status_code == 400

    async def test_file_too_large_returns_413(self, quick_env, tmp_path):
        """File exceeding CAPTURE_MAX_UPLOAD_MB -> 413."""
        # Create a file larger than the default 25MB limit
        large_content = b"x" * (26 * 1024 * 1024)  # 26MB
        files = {"file": ("large.m4a", large_content, "audio/mp4")}
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files=files,
            headers=make_auth_header(),
        )
        assert resp.status_code == 413

    async def test_invalid_captured_at_returns_400(self, quick_env):
        """Invalid captured_at format -> 400."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "test", "captured_at": "not-a-date"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 400

    async def test_omitted_client_uuid_generates_uuid(self, quick_env):
        """Omitting client_uuid -> server generates one, capture created."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "auto uuid test"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "uuid" in data
        assert len(data["uuid"]) == 36  # UUID format
        assert data["is_new"] is True

    async def test_blank_client_uuid_generates_uuid(self, quick_env):
        """Blank client_uuid -> server generates one."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "blank uuid test", "client_uuid": "   "},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "uuid" in data
        assert data["uuid"] != "   "
        assert data["is_new"] is True

    async def test_captured_at_optional_defaults_to_now(self, quick_env):
        """Omitted captured_at -> uses current UTC (approximately)."""
        before = utcnow().replace(tzinfo=None)  # naive UTC for comparison
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "time test"},
            headers=make_auth_header(),
        )
        after = utcnow().replace(tzinfo=None)  # naive UTC for comparison
        assert resp.status_code == 200
        data = resp.json()
        # Verify capture was created with captured_at roughly in range
        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(data["uuid"])
            assert capture.captured_at is not None
            # Allow some tolerance (captured_at is stored as naive UTC)
            assert before <= capture.captured_at <= after


class TestQuickCaptureUrlencoded:
    """Tests for urlencoded form (text-only) compatibility."""

    async def test_text_via_urlencoded_form(self, quick_env):
        """Text capture via application/x-www-form-urlencoded works."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "urlencoded text", "client_uuid": "urlencoded-uuid-test"},
            headers={**make_auth_header(), "Content-Type": "application/x-www-form-urlencoded"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["source"] == "text"
        assert data["status"] == "pending"
        assert data["uuid"] == "urlencoded-uuid-test"


class TestQuickCaptureRetrySemantics:
    """Retry/requeue behaviour of /quick for retryable vs in-flight statuses."""

    @pytest.mark.parametrize("status", [
        CaptureStatus.PENDING.value,
        CaptureStatus.UPLOADED.value,
        CaptureStatus.FAILED.value,
        CaptureStatus.REVIEW.value,
    ])
    async def test_voice_retry_requeues(self, quick_env, status):
        """Retryable statuses are requeued by re-uploading the original audio."""
        from sqlalchemy import func, select

        from app.db.models import Capture

        client_uuid = f"retry-voice-{status}-uuid"
        resp1 = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("first.m4a", b"initial audio", "audio/mp4")},
            data={"client_uuid": client_uuid, "duration_seconds": "7.5"},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200, resp1.text
        capture_id = resp1.json()["id"]

        factory = get_session_factory()
        async with factory() as session:
            await CaptureRepository(session).update_status(capture_id, status)

        resp2 = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("retry.m4a", b"retry audio", "audio/mp4")},
            data={"client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp2.status_code == 200, resp2.text
        data2 = resp2.json()
        assert data2["is_new"] is False
        assert data2["requeued"] is True
        assert data2["status"] == "uploaded"
        assert data2["source"] == "voice"
        assert data2["uuid"] == client_uuid

        async with factory() as session:
            repo = CaptureRepository(session)
            capture = await repo.get_by_uuid(client_uuid)
            assert capture.original_sha256 == hashlib.sha256(b"retry audio").hexdigest()
            # A retry without duration must not wipe the stored value.
            assert capture.duration_seconds == 7.5
            total = (await session.execute(select(func.count()).select_from(Capture))).scalar_one()
            assert total == 1

    @pytest.mark.parametrize("status", [
        CaptureStatus.PENDING.value,
        CaptureStatus.UPLOADED.value,
        CaptureStatus.FAILED.value,
        CaptureStatus.REVIEW.value,
    ])
    async def test_text_retry_requeues(self, quick_env, status):
        client_uuid = f"retry-text-{status}-uuid"
        resp1 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "initial", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200, resp1.text
        capture_id = resp1.json()["id"]

        factory = get_session_factory()
        async with factory() as session:
            await CaptureRepository(session).update_status(capture_id, status)

        resp2 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "retry text", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp2.status_code == 200, resp2.text
        data2 = resp2.json()
        assert data2["is_new"] is False
        assert data2["requeued"] is True
        assert data2["status"] == "pending"
        assert data2["source"] == "text"

        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid(client_uuid)
            assert capture.text_content == "retry text"

    @pytest.mark.parametrize("status", [
        CaptureStatus.TRANSCRIBING.value,
        CaptureStatus.EXTRACTING.value,
        CaptureStatus.VALIDATING.value,
        CaptureStatus.CREATING.value,
    ])
    async def test_in_flight_status_is_not_requeued(self, quick_env, status):
        """In-flight captures are already claimed by the worker: return as-is."""
        client_uuid = f"inflight-{status}-uuid"
        resp1 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "hello", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200, resp1.text
        capture_id = resp1.json()["id"]

        factory = get_session_factory()
        async with factory() as session:
            await CaptureRepository(session).update_status(capture_id, status)

        resp2 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "changed", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp2.status_code == 200, resp2.text
        data2 = resp2.json()
        assert data2["is_new"] is False
        assert data2["requeued"] is False
        assert data2["status"] == status

        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid(client_uuid)
            assert capture.text_content == "hello"
            assert capture.status == status

    async def test_source_mismatch_returns_409(self, quick_env):
        """Reusing a UUID with a different capture source is rejected."""
        client_uuid = "source-mismatch-uuid"
        resp1 = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "note", "client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp1.status_code == 200, resp1.text

        resp2 = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("v.m4a", b"audio", "audio/mp4")},
            data={"client_uuid": client_uuid},
            headers=make_auth_header(),
        )
        assert resp2.status_code == 409


class TestQuickCaptureDuplicateContent:
    """Identical audio bytes in several captures must not break uploads."""

    async def test_duplicate_audio_bytes(self, quick_env):
        audio = b"identical audio bytes for dedup test"
        first = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("a.m4a", audio, "audio/mp4")},
            data={"client_uuid": "dup-a"},
            headers=make_auth_header(),
        )
        assert first.status_code == 200, first.text

        second = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("b.m4a", audio, "audio/mp4")},
            data={"client_uuid": "dup-b"},
            headers=make_auth_header(),
        )
        assert second.status_code == 200, second.text
        assert second.json()["status"] == "uploaded"

        # Re-sending the second capture with the same bytes (same uuid) must also work.
        retry = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("b.m4a", audio, "audio/mp4")},
            data={"client_uuid": "dup-b"},
            headers=make_auth_header(),
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["requeued"] is True

        factory = get_session_factory()
        async with factory() as session:
            repo = CaptureRepository(session)
            found = await repo.get_by_sha256(hashlib.sha256(audio).hexdigest())
            assert found is not None


class TestQuickCaptureFieldTolerance:
    """Legacy field names from the original prompt and loose duration formats."""

    async def test_legacy_uuid_and_text_content_aliases(self, quick_env):
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"uuid": "legacy-alias-uuid", "text_content": "Текст из старого поля"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["uuid"] == "legacy-alias-uuid"
        assert data["source"] == "text"

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid("legacy-alias-uuid")
            assert capture.text_content == "Текст из старого поля"

    async def test_voice_with_legacy_extra_fields_and_textual_duration(self, quick_env):
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("voice.m4a", b"audio-bytes", "audio/mp4")},
            data={
                "uuid": "legacy-voice-uuid",
                "source": "voice",
                "duration_seconds": "2 seconds",
                "original_filename": "voice.m4a",
                "mime_type": "audio/mp4",
                "text_content": "",
            },
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "voice"
        assert data["status"] == "uploaded"
        assert data["uuid"] == "legacy-voice-uuid"

    async def test_voice_duration_parsed_from_comma_decimal(self, quick_env):
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("v.m4a", b"audio", "audio/mp4")},
            data={"client_uuid": "dur-uuid", "duration_seconds": "2,5"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid("dur-uuid")
            assert capture.duration_seconds == 2.5


class TestQuickCaptureRawFileBody:
    """Voice uploads via raw request body (Shortcuts Request Body: File)."""

    async def test_raw_audio_with_headers(self, quick_env):
        audio = b"raw m4a bytes from shortcuts file body"
        client_uuid = "raw-header-uuid"

        resp = await quick_env.post(
            "/api/v1/captures/quick",
            content=audio,
            headers={
                **make_auth_header(),
                "Content-Type": "audio/mp4",
                "X-Client-UUID": client_uuid,
                "X-Captured-At": "2026-12-19T18:15:17+02:00",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["uuid"] == client_uuid
        assert data["source"] == "voice"
        assert data["status"] == "uploaded"
        assert data["is_new"] is True

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid(client_uuid)
            assert capture is not None
            assert capture.original_sha256 == hashlib.sha256(audio).hexdigest()
            assert capture.original_size == len(audio)
            assert capture.original_filename == f"{client_uuid}.m4a"
            assert capture.mime_type == "audio/mp4"
            assert capture.captured_at is not None

    async def test_raw_audio_with_query_params_and_original_filename(self, quick_env):
        audio = b"raw audio with query metadata"
        client_uuid = "raw-query-uuid"

        resp = await quick_env.post(
            "/api/v1/captures/quick",
            content=audio,
            params={
                "client_uuid": client_uuid,
                "captured_at": "2026-12-19T16:30:00Z",
                "original_filename": "voice.m4a",
            },
            headers={
                **make_auth_header(),
                "Content-Type": "audio/x-m4a",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["source"] == "voice"
        assert data["status"] == "uploaded"

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid(client_uuid)
            assert capture is not None
            assert capture.original_filename == "voice.m4a"
            assert capture.mime_type == "audio/x-m4a"

    async def test_raw_audio_octet_stream_treated_as_mp4(self, quick_env):
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            content=b"octet stream audio",
            headers={
                **make_auth_header(),
                "Content-Type": "application/octet-stream",
                "X-Client-UUID": "raw-octet-uuid",
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "uploaded"

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid("raw-octet-uuid")
            assert capture is not None
            assert capture.mime_type == "audio/mp4"

    async def test_raw_audio_unsupported_content_type_returns_415(self, quick_env):
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            content=b"not audio",
            headers={
                **make_auth_header(),
                "Content-Type": "text/plain",
                "X-Client-UUID": "raw-bad-mime-uuid",
            },
        )
        assert resp.status_code == 415

    async def test_raw_empty_body_returns_400(self, quick_env):
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            content=b"",
            headers={
                **make_auth_header(),
                "Content-Type": "audio/mp4",
                "X-Client-UUID": "raw-empty-uuid",
            },
        )
        assert resp.status_code == 400

    async def test_raw_audio_retry_same_uuid_requeues(self, quick_env):
        client_uuid = "raw-retry-uuid"
        headers = {
            **make_auth_header(),
            "Content-Type": "audio/mp4",
            "X-Client-UUID": client_uuid,
        }
        first = await quick_env.post("/api/v1/captures/quick", content=b"first raw", headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["is_new"] is True

        second = await quick_env.post("/api/v1/captures/quick", content=b"second raw", headers=headers)
        assert second.status_code == 200, second.text
        data2 = second.json()
        assert data2["is_new"] is False
        assert data2["requeued"] is True
        assert data2["uuid"] == client_uuid

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid(client_uuid)
            assert capture.original_sha256 == hashlib.sha256(b"second raw").hexdigest()

    async def test_file_field_sent_as_text_returns_400_with_hint(self, quick_env):
        """Shortcuts form row configured as Text sends the recording name, not bytes."""
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": (None, "Audio Recording 2026-12-19 at 18.15.17")},
            data={"client_uuid": "file-as-text-uuid", "captured_at": "2026-12-19T18:15:17+02:00"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 400
        detail = resp.json()["detail"].lower()
        assert "uploaded file" in detail

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid("file-as-text-uuid")
            assert capture is None


class TestQuickCaptureMimeAndTimeTolerance:
    """iOS reports odd MIME types and date-only timestamps; accept/normalize them."""

    async def test_audio_vnd_wave_is_accepted(self, quick_env):
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("recording.wav", b"RIFFwave", "audio/vnd.wave")},
            data={"client_uuid": "wave-mime-uuid"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "uploaded"

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid("wave-mime-uuid")
            assert capture is not None
            assert capture.mime_type == "audio/vnd.wave"

    async def test_uppercase_mime_with_parameters_is_normalized(self, quick_env):
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            files={"file": ("recording.m4a", b"m4a bytes", "Audio/M4A; charset=binary")},
            data={"client_uuid": "upper-mime-uuid"},
            headers=make_auth_header(),
        )
        assert resp.status_code == 200, resp.text

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid("upper-mime-uuid")
            assert capture is not None
            assert capture.mime_type == "audio/m4a"

    async def test_unsupported_mime_415_logs_real_type(self, quick_env, caplog):
        import logging

        with caplog.at_level(logging.WARNING, logger="app.api.captures"):
            resp = await quick_env.post(
                "/api/v1/captures/quick",
                files={"file": ("clip.mp4", b"not audio", "video/mp4")},
                headers=make_auth_header(),
            )
        assert resp.status_code == 415
        assert "video/mp4" in caplog.text

    async def test_date_only_captured_at_uses_current_time(self, quick_env):
        before = utcnow().replace(tzinfo=None)
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={"text": "date only", "client_uuid": "date-only-uuid", "captured_at": "2026-12-19"},
            headers=make_auth_header(),
        )
        after = utcnow().replace(tzinfo=None)
        assert resp.status_code == 200, resp.text

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid("date-only-uuid")
            assert capture is not None
            assert before <= capture.captured_at <= after

    async def test_midnight_captured_at_uses_current_time(self, quick_env):
        before = utcnow().replace(tzinfo=None)
        resp = await quick_env.post(
            "/api/v1/captures/quick",
            data={
                "text": "midnight",
                "client_uuid": "midnight-uuid",
                "captured_at": "2026-12-19T00:00:00",
            },
            headers=make_auth_header(),
        )
        after = utcnow().replace(tzinfo=None)
        assert resp.status_code == 200, resp.text

        factory = get_session_factory()
        async with factory() as session:
            capture = await CaptureRepository(session).get_by_uuid("midnight-uuid")
            assert capture is not None
            assert before <= capture.captured_at <= after


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
