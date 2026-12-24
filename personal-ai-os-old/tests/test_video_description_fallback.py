"""Tests for description-based fallbacks when audio/AI is unavailable."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.services.video_processing import (
    VideoProcessingService,
    _clean_transcript,
    _fallback_title_and_summary,
)


def _capture(**overrides):
    data = dict(
        video_title="Video by s.liftzzz",
        video_description=(
            "1. Жир в основном на животе - руки и ноги относительно сухие.\n"
            "Это индикатор, что организм реагирует на питание."
        ),
        video_tags=None,
        video_upload_date=None,
        video_like_count=None,
        video_comment_count=None,
        video_duration_seconds=7,
        full_transcript="<noise>",
        text_content="<noise>",
        ocr_text="Текст с экрана",
    )
    data.update(overrides)
    return SimpleNamespace(**data)


def _service(provider=None, fallback=None):
    service = VideoProcessingService.__new__(VideoProcessingService)
    service.primary_provider = provider
    service.fallback_provider = fallback
    return service


class TestCleanTranscript:
    @pytest.mark.parametrize(
        "text",
        ["<noise>", "[Music]", "[музыка]", "<|endoftext|>", "(applause)", "<silence>", "...", "12345"],
    )
    def test_noise_markers_become_empty(self, text):
        assert _clean_transcript(text) == ""

    def test_real_speech_kept(self):
        assert _clean_transcript("Привет, это полезное видео.") == "Привет, это полезное видео."

    def test_noise_marker_removed_from_speech(self):
        assert _clean_transcript("[Music] Полезный совет") == "Полезный совет"


class TestDescriptionFallback:
    def test_fallback_uses_description_when_transcript_is_noise(self):
        capture = _capture()
        title, summary = _fallback_title_and_summary(capture, _clean_transcript(capture.full_transcript), capture.ocr_text)
        assert title == "Жир в основном на животе - руки и ноги относительно сухие"
        assert "организм реагирует на питание" in summary
        assert "<noise>" not in summary

    @pytest.mark.asyncio
    async def test_summarize_falls_back_to_description_on_503(self):
        capture = _capture()
        provider = SimpleNamespace(
            chat_completion=AsyncMock(side_effect=RuntimeError("503 Service Unavailable"))
        )
        with patch("app.services.video_processing.asyncio.sleep", new=AsyncMock()):
            title, summary = await _service(provider=provider)._summarize_video(capture)

        assert provider.chat_completion.await_count == 2
        assert title == "Жир в основном на животе - руки и ноги относительно сухие"
        assert "организм реагирует на питание" in summary
        assert "<noise>" not in summary

    @pytest.mark.asyncio
    async def test_summarize_prompt_prefers_description_when_no_transcript(self):
        capture = _capture()
        provider = SimpleNamespace(
            chat_completion=AsyncMock(
                return_value=SimpleNamespace(
                    content='{"title": "Как убрать живот", "summary": "Описание на основе видео."}'
                )
            )
        )
        title, summary = await _service(provider=provider)._summarize_video(capture)
        prompt = provider.chat_completion.await_args.args[0].messages[0]["content"]

        assert "организм реагирует на питание" in prompt
        assert "Текст с экрана" in prompt
        assert "<noise>" not in prompt
        assert title == "Как убрать живот"
        assert summary == "Описание на основе видео."
