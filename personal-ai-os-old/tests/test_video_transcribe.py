"""Tests for audio chunk transcript merging."""
from __future__ import annotations

import pytest

from app.services.video_audio import merge_transcripts


class TestMergeTranscripts:
    """merge_transcripts combines chunk results in order with overlap dedup."""

    def test_merges_in_order(self):
        chunks = [
            {"index": 1, "text": "second part", "start_seconds": 10.0, "end_seconds": 20.0},
            {"index": 0, "text": "first part", "start_seconds": 0.0, "end_seconds": 10.0},
        ]
        result = merge_transcripts(chunks)
        assert result == "first part second part"

    def test_skips_empty_chunks(self):
        chunks = [
            {"index": 0, "text": "hello", "start_seconds": 0.0, "end_seconds": 5.0},
            {"index": 1, "text": "", "start_seconds": 5.0, "end_seconds": 10.0},
            {"index": 2, "text": "world", "start_seconds": 10.0, "end_seconds": 15.0},
        ]
        assert merge_transcripts(chunks) == "hello world"

    def test_returns_empty_for_no_chunks(self):
        assert merge_transcripts([]) == ""
        assert merge_transcripts([{"index": 0, "text": "", "start_seconds": 0.0, "end_seconds": 1.0}]) == ""

    def test_deduplicates_overlap(self):
        # Overlap at the boundary should not duplicate the tail sentence.
        chunks = [
            {"index": 0, "text": "Hello world. This is a test.", "start_seconds": 0.0, "end_seconds": 10.0},
            {"index": 1, "text": "This is a test. And more content.", "start_seconds": 9.0, "end_seconds": 20.0},
        ]
        result = merge_transcripts(chunks)
        # "This is a test." appears at the end of chunk 0 and start of chunk 1 -> deduped.
        assert result.count("This is a test.") == 1
        assert result.startswith("Hello world.")
        assert result.endswith("And more content.")
