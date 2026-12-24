"""Tests for yt-dlp audio download format selection in video_extraction."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.services.video_extraction import download_audio


class _FakeYoutubeDL:
    """Minimal yt-dlp stand-in that records options and writes the output file."""

    last_opts: dict | None = None

    def __init__(self, opts):
        self.opts = opts
        _FakeYoutubeDL.last_opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def download(self, urls):
        out = self.opts["outtmpl"].replace("%(ext)s", "mp3")
        Path(out).write_bytes(b"ID3fake-audio")


def _fake_yt_dlp_module():
    return SimpleNamespace(YoutubeDL=_FakeYoutubeDL)


class TestDownloadAudioFormatSelection:
    @pytest.mark.asyncio
    async def test_tiktok_downloads_mp4_video_with_synced_audio(self, tmp_path):
        out = tmp_path / "clip.audio"
        with patch.dict(sys.modules, {"yt_dlp": _fake_yt_dlp_module()}):
            result = await download_audio(
                "https://93.184.216.34/video/1", out, platform="tiktok"
            )

        opts = _FakeYoutubeDL.last_opts
        assert opts is not None
        assert opts["format"].startswith("best[ext=mp4]")
        assert result["path"].endswith(".audio.mp3")
        assert result["size"] == len(b"ID3fake-audio")

    @pytest.mark.asyncio
    async def test_youtube_uses_audio_only_stream(self, tmp_path):
        out = tmp_path / "clip.audio"
        with patch.dict(sys.modules, {"yt_dlp": _fake_yt_dlp_module()}):
            await download_audio("https://93.184.216.34/video/1", out, platform="youtube")

        opts = _FakeYoutubeDL.last_opts
        assert opts is not None
        assert opts["format"] == "bestaudio/best"

    @pytest.mark.asyncio
    async def test_default_platform_uses_audio_only_stream(self, tmp_path):
        out = tmp_path / "clip.audio"
        with patch.dict(sys.modules, {"yt_dlp": _fake_yt_dlp_module()}):
            await download_audio("https://93.184.216.34/video/1", out)

        opts = _FakeYoutubeDL.last_opts
        assert opts is not None
        assert opts["format"] == "bestaudio/best"
