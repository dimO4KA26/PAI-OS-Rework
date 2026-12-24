"""Tests for video URL normalization and deduplication helpers."""
from __future__ import annotations

import pytest

from app.services.video_processing import _extract_platform_video_id, _normalize_url


class TestNormalizeUrl:
    """_normalize_url strips tracking params and fragments for dedup."""

    def test_strips_fragment(self):
        assert _normalize_url("https://youtu.be/abc#t=10") == "https://youtu.be/abc"

    def test_strips_utm_params(self):
        assert _normalize_url(
            "https://youtube.com/watch?v=abc&utm_source=email&utm_campaign=x"
        ) == "https://youtube.com/watch?v=abc"

    def test_strips_multiple_tracking_params(self):
        assert _normalize_url(
            "https://tiktok.com/@u/video/1?si=share&source=web&fbclid=123"
        ) == "https://tiktok.com/@u/video/1"

    def test_preserves_non_tracking_params(self):
        assert _normalize_url("https://youtube.com/watch?v=abc&list=PLx") == "https://youtube.com/watch?v=abc&list=PLx"

    def test_handles_no_query(self):
        assert _normalize_url("https://youtu.be/abc") == "https://youtu.be/abc"

    def test_handles_empty(self):
        assert _normalize_url("") == ""


class TestExtractPlatformVideoId:
    """_extract_platform_video_id pulls the platform-specific video id."""

    @pytest.mark.parametrize(
        "url,expected",
        [
            ("https://youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
            ("https://youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ],
    )
    def test_youtube(self, url, expected):
        assert _extract_platform_video_id(url, "youtube") == expected

    @pytest.mark.parametrize(
        "url,expected",
        [
            ("https://www.tiktok.com/@user/video/1234567890", "1234567890"),
            ("https://vm.tiktok.com/ZMJabc123/", None),
        ],
    )
    def test_tiktok(self, url, expected):
        assert _extract_platform_video_id(url, "tiktok") == expected

    def test_unknown_platform_returns_none(self):
        assert _extract_platform_video_id("https://vimeo.com/123", "vimeo") is None
        assert _extract_platform_video_id("https://example.com/x", "unknown") is None
