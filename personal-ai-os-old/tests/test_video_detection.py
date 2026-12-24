"""Tests for video link detection, validation, and SSRF protection."""
from __future__ import annotations

import pytest

from app.services.video_extraction import (
    _detect_platform,
    detect_video_url,
    validate_video_url,
)


class TestDetectVideoUrl:
    """detect_video_url finds supported video URLs in free text."""

    @pytest.mark.parametrize(
        "text,expected_platform",
        [
            ("Check this out https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube"),
            ("Short: https://youtu.be/dQw4w9WgXcQ cool", "youtube"),
            ("TikTok https://www.tiktok.com/@user/video/1234567890", "tiktok"),
            ("VM short https://vm.tiktok.com/ZMJabc/", "tiktok"),
            ("Mixed text https://vimeo.com/12345 end", "vimeo"),
        ],
    )
    def test_detects_supported_video_urls(self, text, expected_platform):
        result = detect_video_url(text)
        assert result is not None
        url, platform = result
        assert platform == expected_platform
        assert url.startswith("http")

    def test_returns_none_for_plain_text(self):
        assert detect_video_url("Just some text with no links") is None
        assert detect_video_url("") is None
        assert detect_video_url(None) is None

    @pytest.mark.parametrize(
        "text",
        [
            "https://example.com/page",
            "https://google.com/search?q=test",
            "ftp://youtube.com/watch?v=x",
            "localhost:8000/video",
        ],
    )
    def test_ignores_unsupported_urls(self, text):
        assert detect_video_url(text) is None

    def test_strips_trailing_punctuation(self):
        result = detect_video_url("See https://youtu.be/dQw4w9WgXcQ.")
        assert result is not None
        assert result[0] == "https://youtu.be/dQw4w9WgXcQ"


class TestValidateVideoUrl:
    """validate_video_url enforces SSRF and scheme safety."""

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ",
            "https://www.tiktok.com/@user/video/1234567890",
        ],
    )
    def test_allows_public_https_video_urls(self, url):
        assert validate_video_url(url) == url

    @pytest.mark.parametrize(
        "url",
        [
            "http://localhost/test",
            "https://127.0.0.1/secret",
            "http://192.168.1.1/internal",
            "http://10.0.0.5/private",
            "http://172.16.0.1/hidden",
            "http://[::1]/loopback",
            "file:///etc/passwd",
            "ftp://youtube.com/x",
        ],
    )
    def test_rejects_unsafe_urls(self, url):
        assert validate_video_url(url) is None

    def test_rejects_urls_with_credentials(self):
        assert validate_video_url("https://user:pass@youtube.com/x") is None

    def test_rejects_empty(self):
        assert validate_video_url("") is None
        assert validate_video_url(None) is None


class TestDetectPlatform:
    """_detect_platform identifies platform from hostname."""

    @pytest.mark.parametrize(
        "url,expected",
        [
            ("https://www.youtube.com/watch?v=x", "youtube"),
            ("https://youtu.be/x", "youtube"),
            ("https://m.youtube.com/watch?v=x", "youtube"),
            ("https://www.tiktok.com/@u/video/1", "tiktok"),
            ("https://vm.tiktok.com/ZMJ/", "tiktok"),
            ("https://vimeo.com/123", "vimeo"),
            ("https://instagram.com/reel/ABC", "instagram"),
            ("https://example.com/x", "unknown"),
        ],
    )
    def test_platform_detection(self, url, expected):
        assert _detect_platform(url) == expected
