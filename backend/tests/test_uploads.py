"""Upload validation: iPhone Shortcut voice formats and size limits."""

import pytest

from app.services.uploads import (
    MAX_UPLOAD_BYTES,
    UnsupportedUploadError,
    normalize_mime,
    save_upload,
    validate_upload,
)


@pytest.mark.parametrize(
    "content_type",
    [
        "audio/mp4",
        "audio/x-m4a",
        "audio/m4a",
        "audio/aac",
        "audio/mp4; codecs=mp4a.40.2",
        " Audio/M4A ; charset=binary",
    ],
)
def test_iphone_voice_mime_types_are_accepted(content_type):
    mime, extension = validate_upload("voice", "Запись.m4a", content_type)
    assert mime == normalize_mime(content_type)
    assert extension in {".m4a", ".aac"}


def test_voice_without_content_type_falls_back_to_suffix():
    assert validate_upload("voice", "Запись.m4a", None) == ("audio/mp4", ".m4a")
    assert validate_upload("voice", "Запись.m4a", "") == ("audio/mp4", ".m4a")


def test_unknown_type_is_still_rejected():
    with pytest.raises(UnsupportedUploadError):
        validate_upload("voice", "voice.m4a", "application/octet-stream")
    with pytest.raises(UnsupportedUploadError):
        validate_upload("voice", "voice.bin", None)


def test_upload_size_limits_are_unchanged():
    assert MAX_UPLOAD_BYTES == {"photo": 8 * 1024 * 1024, "voice": 15 * 1024 * 1024}


@pytest.mark.asyncio
async def test_save_upload_accepts_m4a_without_content_type(capture_paths):
    uploads = capture_paths[1]
    stored = await save_upload("voice", "Запись.m4a", None, b"voice-bytes")
    assert stored.mime_type == "audio/mp4"
    assert stored.path.suffix == ".m4a"
    assert stored.path.parent == uploads
    assert stored.path.read_bytes() == b"voice-bytes"
