"""Capture text preservation, AI metadata and local path safety."""

import base64
import json

import pytest
from sqlalchemy import select

from app.ai import AIConfigurationError, AIResponse, AIRole, AIRouter, ImageInput
from app.core.config import Settings
from app.core.paths import CapturePathError, validate_capture_path
from app.db import Capture, Entry, session_scope
from app.db.repositories import CaptureRepository, UserRepository
from app.services.captures import CaptureProcessor


class FakeRouter:
    def __init__(self, *, unavailable=()):
        self.unavailable = set(unavailable)
        self.calls = []

    async def audio(self, audio, **kwargs):
        self.calls.append(("audio", audio, kwargs))
        if "audio" in self.unavailable:
            raise AIConfigurationError("Audio provider is not configured")
        return AIResponse("spoken transcript", "groq-test", "whisper-test", AIRole.audio)

    async def vision(self, prompt, images):
        self.calls.append(("vision", prompt, images))
        if "vision" in self.unavailable:
            raise AIConfigurationError("Vision provider is not configured")
        return AIResponse("photo description", "gemini-vision", "vision-test", AIRole.vision)

    async def text(self, prompt):
        self.calls.append(("text", prompt))
        return AIResponse(
            json.dumps({"kind": "entry", "title": "classified", "summary": ""}),
            "gemini-text",
            "text-test",
            AIRole.text,
        )


async def create_capture(database, source, payload):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        capture = await CaptureRepository(session).create(user.id, source, payload)
        return capture.id


async def process(database, capture_id, router):
    async with session_scope(database) as session:
        capture = await session.get(Capture, capture_id)
        return await CaptureProcessor(router).process(capture, session)


async def entry(database, capture_id):
    async with session_scope(database) as session:
        return await session.scalar(select(Entry).where(Entry.capture_id == capture_id))


@pytest.mark.asyncio
async def test_voice_transcribes_even_with_caption_and_records_all_steps(database):
    capture_id = await create_capture(
        database,
        "voice",
        {"caption": "my caption", "audio": base64.b64encode(b"voice").decode()},
    )
    router = FakeRouter()
    result = await process(database, capture_id, router)
    item = await entry(database, capture_id)
    assert item.content == "my caption\n\nspoken transcript"
    assert router.calls[0][0] == "audio" and router.calls[0][1] == b"voice"
    assert "my caption" in router.calls[1][1] and "spoken transcript" in router.calls[1][1]
    assert result["ai_steps"] == {
        "audio": {"provider": "groq-test", "model": "whisper-test"},
        "text": {"provider": "gemini-text", "model": "text-test"},
    }
    assert item.metadata_json["ai_providers"] == {"audio": "groq-test", "text": "gemini-text"}
    assert item.metadata_json["ai_models"] == {"audio": "whisper-test", "text": "text-test"}
    assert item.metadata_json["ai_provider"] == "groq-test"
    assert item.metadata_json["audio_provider"] == "groq-test"
    assert item.metadata_json["text_model"] == "text-test"


@pytest.mark.asyncio
async def test_photo_preserves_caption_and_records_vision_and_text(database):
    capture_id = await create_capture(
        database,
        "photo",
        {"caption": "my photo", "images": [{"data": base64.b64encode(b"photo").decode()}]},
    )
    router = FakeRouter()
    result = await process(database, capture_id, router)
    item = await entry(database, capture_id)
    assert item.content == "my photo\n\nphoto description"
    assert router.calls[0][0] == "vision"
    assert isinstance(router.calls[0][2][0], ImageInput)
    assert "my photo" in router.calls[1][1] and "photo description" in router.calls[1][1]
    assert result["ai_steps"] == {
        "vision": {"provider": "gemini-vision", "model": "vision-test"},
        "text": {"provider": "gemini-text", "model": "text-test"},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("source", "payload", "step"),
    [
        ("voice", {"caption": "keep voice", "audio": base64.b64encode(b"voice").decode()}, "audio"),
        (
            "photo",
            {"caption": "keep photo", "images": [{"data": base64.b64encode(b"photo").decode()}]},
            "vision",
        ),
    ],
)
async def test_ai_configuration_errors_preserve_caption_and_continue(
    database, source, payload, step
):
    capture_id = await create_capture(database, source, payload)
    router = FakeRouter(unavailable=(step,))
    result = await process(database, capture_id, router)
    item = await entry(database, capture_id)
    assert item.content == payload["caption"]
    assert result["ai_errors"][step]["type"] == "AIConfigurationError"
    assert result["ai_steps"][step] == {
        "provider": None,
        "model": None,
        "status": "unavailable",
    }
    assert result["ai_steps"]["text"] == {"provider": "gemini-text", "model": "text-test"}


@pytest.mark.asyncio
async def test_missing_real_ai_keys_keep_caption_and_record_configured_steps(database):
    capture_id = await create_capture(
        database,
        "voice",
        {"caption": "keep", "audio": base64.b64encode(b"voice").decode()},
    )
    config = Settings(gemini_api_key=None, groq_api_key=None, ai_fallback_provider="none")
    async with AIRouter(config) as router:
        result = await process(database, capture_id, router)
    item = await entry(database, capture_id)
    assert item.content == "keep"
    assert result["ai_steps"]["audio"] == {
        "provider": "groq",
        "model": "whisper-large-v3-turbo",
        "status": "unavailable",
    }
    assert result["ai_steps"]["text"]["provider"] == "gemini"
    assert result["ai_errors"]["audio"]["type"] == "AIConfigurationError"


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["voice", "photo"])
async def test_capture_rejects_outside_file_before_read(database, tmp_path, capture_paths, source):
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"private")
    payload = (
        {"audio": {"path": str(outside)}}
        if source == "voice"
        else {"image": {"path": str(outside)}}
    )
    capture_id = await create_capture(database, source, payload)
    router = FakeRouter()
    with pytest.raises(CapturePathError, match="outside allowed"):
        await process(database, capture_id, router)
    assert router.calls == [] and outside.read_bytes() == b"private"


@pytest.mark.asyncio
async def test_capture_rejects_symlink_escape_before_read(database, tmp_path, capture_paths):
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(b"private")
    link = capture_paths[1] / "link.jpg"
    link.symlink_to(outside)
    capture_id = await create_capture(database, "photo", {"image": {"path": str(link)}})
    with pytest.raises(CapturePathError, match="outside allowed"):
        await process(database, capture_id, FakeRouter())
    assert outside.read_bytes() == b"private"


def test_capture_path_rejects_traversal(capture_paths):
    with pytest.raises(CapturePathError, match="outside allowed"):
        validate_capture_path("data/uploads/../../outside.bin")
    allowed = capture_paths[1] / "safe.bin"
    assert validate_capture_path(allowed) == allowed


@pytest.mark.asyncio
async def test_capture_reads_project_relative_upload_path(database, capture_paths):
    path = capture_paths[1] / "voice.ogg"
    path.write_bytes(b"voice")
    capture_id = await create_capture(
        database, "voice", {"audio": {"path": "data/uploads/voice.ogg"}}
    )
    router = FakeRouter()
    result = await process(database, capture_id, router)
    assert router.calls[0][1] == b"voice"
    assert result["ai_steps"]["audio"]["provider"] == "groq-test"
