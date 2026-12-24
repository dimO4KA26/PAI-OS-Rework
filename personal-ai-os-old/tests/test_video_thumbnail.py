"""Tests for local thumbnail download/compression helpers and media serving."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

import app.config
from app.main import app as fastapi_app
from app.services import video_thumbnail
from app.services.video_thumbnail import (
    download_thumbnail,
    thumbnail_entry_image_url,
)


class TestThumbnailUrlMapping:
    def test_none_returns_none(self):
        assert thumbnail_entry_image_url(None) is None
        assert thumbnail_entry_image_url("") is None

    def test_remote_url_is_kept(self):
        url = "https://i.ytimg.com/vi/abc/hqdefault.jpg"
        assert thumbnail_entry_image_url(url) == url

    def test_local_path_maps_to_media_endpoint(self, monkeypatch):
        settings = app.config.get_settings()
        monkeypatch.setattr(settings, "PUBLIC_URL", "")
        assert (
            thumbnail_entry_image_url("data/thumbnails/abc-123.jpg")
            == "/media/thumbnails/abc-123.jpg"
        )

    def test_public_url_prefix_is_applied(self, monkeypatch):
        settings = app.config.get_settings()
        monkeypatch.setattr(settings, "PUBLIC_URL", "https://example.test/")
        assert (
            thumbnail_entry_image_url("data/thumbnails/abc-123.jpg")
            == "https://example.test/media/thumbnails/abc-123.jpg"
        )


class TestDownloadThumbnail:
    async def test_unsafe_url_returns_none(self, tmp_path):
        result = await download_thumbnail("http://127.0.0.1/x.jpg", tmp_path, "x.jpg")
        assert result is None

    async def test_cached_file_returned_without_download(self, tmp_path):
        target = tmp_path / "cached.jpg"
        target.write_bytes(b"\xff\xd8\xff\xd9")
        # Numeric public IP resolves locally without DNS access.
        result = await download_thumbnail("https://93.184.216.34/thumb.jpg", tmp_path, "cached.jpg")
        assert result == target

    async def test_download_failure_returns_none(self, tmp_path):
        with patch.object(
            video_thumbnail, "_download_raw", new=AsyncMock(return_value=(False, ""))
        ):
            result = await download_thumbnail(
                "https://93.184.216.34/thumb.jpg", tmp_path, "missing.jpg"
            )
        assert result is None
        assert not (tmp_path / "missing.jpg").exists()

    async def test_successful_download_and_compress(self, tmp_path):
        target = tmp_path / "new.jpg"

        async def fake_download(url, raw_path):
            raw_path.write_bytes(b"raw-image")
            return True, "image/jpeg"

        def fake_compress(raw_path, out_path, max_width):
            out_path.write_bytes(b"\xff\xd8\xff\xd9")
            return True

        with patch.object(video_thumbnail, "_download_raw", new=fake_download), patch.object(
            video_thumbnail, "_compress_thumbnail", new=fake_compress
        ):
            result = await download_thumbnail(
                "https://93.184.216.34/thumb.jpg", tmp_path, "new.jpg"
            )
        assert result == target
        assert target.exists()

    async def test_too_large_output_is_discarded(self, tmp_path, monkeypatch):
        settings = app.config.get_settings()
        monkeypatch.setattr(settings, "VIDEO_THUMBNAIL_MAX_SIZE_MB", 1)

        async def fake_download(url, raw_path):
            raw_path.write_bytes(b"raw-image")
            return True, "image/png"

        def fake_compress(raw_path, out_path, max_width):
            out_path.write_bytes(b"x" * (2 * 1024 * 1024))
            return True

        with patch.object(video_thumbnail, "_download_raw", new=fake_download), patch.object(
            video_thumbnail, "_compress_thumbnail", new=fake_compress
        ):
            result = await download_thumbnail(
                "https://93.184.216.34/thumb.jpg", tmp_path, "big.jpg"
            )
        assert result is None
        assert not (tmp_path / "big.jpg").exists()


class TestThumbnailMediaEndpoint:
    async def test_serves_existing_thumbnail(self, tmp_path, monkeypatch):
        settings = app.config.get_settings()
        monkeypatch.setattr(settings, "VIDEO_THUMBNAIL_DIR", tmp_path)
        (tmp_path / "abc.jpg").write_bytes(b"\xff\xd8\xff\xd9")

        transport = httpx.ASGITransport(app=fastapi_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/media/thumbnails/abc.jpg")
        assert resp.status_code == 200
        assert resp.content == b"\xff\xd8\xff\xd9"

    async def test_rejects_missing_and_traversal(self, tmp_path, monkeypatch):
        settings = app.config.get_settings()
        monkeypatch.setattr(settings, "VIDEO_THUMBNAIL_DIR", tmp_path)

        transport = httpx.ASGITransport(app=fastapi_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            missing = await client.get("/media/thumbnails/missing.jpg")
            traversal = await client.get("/media/thumbnails/..%2Fsecret.txt")
        assert missing.status_code == 404
        assert traversal.status_code == 404
