"""Audio extraction and chunking for long videos using ffmpeg.

Responsibilities:
- Extract audio from a downloaded video file into a provider-friendly format
- Split audio into overlapping chunks (default ~12 min chunks, small overlap)
- Enforce configured resource limits (duration, file size, concurrency)
- Clean up temporary files after processing
- Never load entire large audio into RAM unnecessarily
"""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()

# Output audio format accepted by Whisper-compatible transcription providers.
OUTPUT_AUDIO_FORMAT = "mp3"
OUTPUT_AUDIO_CODEC = "libmp3lame"
OUTPUT_AUDIO_BITRATE = "64k"
OUTPUT_AUDIO_SAMPLE_RATE = "16000"
OUTPUT_AUDIO_CHANNELS = "1"


@dataclass
class AudioChunk:
    """A single audio chunk ready for transcription."""

    index: int
    start_seconds: float
    end_seconds: float
    path: Path
    size_bytes: int


@dataclass
class AudioPrepResult:
    """Result of preparing audio for transcription."""

    source_path: Path
    total_duration_seconds: float
    chunks: list[AudioChunk]
    temp_dir: Path  # caller must clean up


class AudioPrepError(Exception):
    """Raised when audio extraction or chunking fails."""


def _ffprobe_duration(path: Path) -> float:
    """Return duration in seconds using ffprobe, or raise AudioPrepError."""
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            raise AudioPrepError(f"ffprobe failed: {result.stderr.strip()[:300]}")
        return float(result.stdout.strip() or "0")
    except FileNotFoundError as exc:
        raise AudioPrepError("ffmpeg/ffprobe not installed on the server") from exc
    except (ValueError, subprocess.TimeoutExpired) as exc:
        raise AudioPrepError(f"ffprobe error: {exc}") from exc


def _extract_audio(source: Path, output: Path) -> None:
    """Extract audio from video file to mp3 (mono, 16kHz, 64kbps)."""
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-vn",
                "-acodec",
                OUTPUT_AUDIO_CODEC,
                "-ab",
                OUTPUT_AUDIO_BITRATE,
                "-ar",
                OUTPUT_AUDIO_SAMPLE_RATE,
                "-ac",
                str(OUTPUT_AUDIO_CHANNELS),
                str(output),
            ],
            capture_output=True,
            text=True,
            timeout=600,
        )
    except FileNotFoundError as exc:
        raise AudioPrepError("ffmpeg not installed on the server") from exc
    except subprocess.TimeoutExpired as exc:
        raise AudioPrepError(f"ffmpeg audio extraction timed out: {exc}") from exc

    if not output.exists() or output.stat().st_size == 0:
        raise AudioPrepError("ffmpeg produced no audio output")


def _split_audio(
    audio_path: Path,
    chunk_duration: float,
    overlap: float,
    temp_dir: Path,
) -> list[AudioChunk]:
    """Split an audio file into overlapping chunks using ffmpeg stream copy/re-encode.

    Returns chunks in original order. Each chunk is a separate mp3 file.
    """
    total_duration = _ffprobe_duration(audio_path)
    if total_duration <= 0:
        raise AudioPrepError("Audio duration could not be determined")

    chunks: list[AudioChunk] = []
    index = 0
    start = 0.0

    while start < total_duration:
        end = min(start + chunk_duration, total_duration)
        chunk_path = temp_dir / f"chunk_{index:04d}.mp3"

        try:
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{start:.3f}",
                    "-to",
                    f"{end:.3f}",
                    "-i",
                    str(audio_path),
                    "-c",
                    "copy",
                    str(chunk_path),
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
        except subprocess.TimeoutExpired as exc:
            raise AudioPrepError(f"ffmpeg chunk {index} timed out: {exc}") from exc

        if not chunk_path.exists() or chunk_path.stat().st_size == 0:
            # If stream copy failed (e.g. codec mismatch), re-encode this chunk.
            try:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-ss",
                        f"{start:.3f}",
                        "-to",
                        f"{end:.3f}",
                        "-i",
                        str(audio_path),
                        "-acodec",
                        OUTPUT_AUDIO_CODEC,
                        "-ab",
                        OUTPUT_AUDIO_BITRATE,
                        "-ar",
                        OUTPUT_AUDIO_SAMPLE_RATE,
                        "-ac",
                        str(OUTPUT_AUDIO_CHANNELS),
                        str(chunk_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
            except subprocess.TimeoutExpired as exc:
                raise AudioPrepError(f"ffmpeg chunk {index} re-encode timed out: {exc}") from exc

        size = chunk_path.stat().st_size if chunk_path.exists() else 0
        chunks.append(
            AudioChunk(
                index=index,
                start_seconds=start,
                end_seconds=end,
                path=chunk_path,
                size_bytes=size,
            )
        )

        index += 1
        if end >= total_duration:
            break
        start = end - overlap  # overlap to avoid losing words at boundaries

    return chunks


async def prepare_audio_for_transcription(
    audio_path: Path | str,
) -> AudioPrepResult:
    """Extract audio (if needed) and split into chunks for transcription.

    Returns an AudioPrepResult. The caller is responsible for cleaning up
    ``result.temp_dir`` after transcription completes.
    """
    source = Path(audio_path)
    if not source.exists():
        raise AudioPrepError(f"Audio file not found: {source}")

    # Enforce duration limit.
    duration = _ffprobe_duration(source)
    max_duration = settings.VIDEO_MAX_DURATION_SECONDS
    if duration > max_duration:
        raise AudioPrepError(
            f"Video duration {duration:.0f}s exceeds max {max_duration}s",
        )

    # Enforce file size limit.
    size_mb = source.stat().st_size / (1024 * 1024)
    if size_mb > settings.VIDEO_MAX_DOWNLOAD_MB:
        raise AudioPrepError(
            f"Audio file {size_mb:.1f}MB exceeds max {settings.VIDEO_MAX_DOWNLOAD_MB}MB",
        )

    # Work in a dedicated temp dir so cleanup is trivial.
    temp_dir = Path(tempfile.mkdtemp(prefix="paios-video-audio-"))
    # Restrict temp dir to owner only.
    try:
        os.chmod(temp_dir, stat.S_IRWXU)
    except OSError:
        pass

    # Extract to mp3 if not already mp3.
    extracted = temp_dir / "audio.mp3"
    if source.suffix.lower() == ".mp3":
        extracted = source  # already mp3; no re-encode needed
    else:
        _extract_audio(source, extracted)

    # Chunk if longer than the configured chunk duration.
    chunk_duration = settings.VIDEO_CHUNK_DURATION_SECONDS
    overlap = settings.VIDEO_CHUNK_OVERLAP_SECONDS

    if duration <= chunk_duration:
        chunks = [
            AudioChunk(
                index=0,
                start_seconds=0.0,
                end_seconds=duration,
                path=extracted,
                size_bytes=extracted.stat().st_size,
            )
        ]
    else:
        chunks = _split_audio(extracted, chunk_duration, overlap, temp_dir)

    logger.info(
        "Prepared audio: duration=%.0fs, chunks=%d, chunk_duration=%ds, overlap=%ds",
        duration,
        len(chunks),
        chunk_duration,
        overlap,
    )

    return AudioPrepResult(
        source_path=source,
        total_duration_seconds=duration,
        chunks=chunks,
        temp_dir=temp_dir,
    )


async def transcribe_chunk(
    chunk: AudioChunk,
    provider_transcribe_fn,
    semaphore: asyncio.Semaphore | None = None,
) -> dict[str, Any]:
    """Transcribe a single chunk with bounded concurrency.

    ``provider_transcribe_fn`` is an async callable(path) -> str | None.
    """
    async def _run() -> dict[str, Any]:
        async with (semaphore or asyncio.Semaphore(1)):
            try:
                text = await provider_transcribe_fn(str(chunk.path))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Chunk %d transcription raised: %s", chunk.index, exc)
                text = None
        return {
            "index": chunk.index,
            "start_seconds": chunk.start_seconds,
            "end_seconds": chunk.end_seconds,
            "text": text or "",
            "success": bool(text),
        }

    return await _run()


def merge_transcripts(chunk_results: list[dict[str, Any]]) -> str:
    """Merge chunk transcripts into one coherent transcript.

    Removes near-duplicate sentences caused by chunk overlap by comparing
    each new sentence against the tail of the accumulated transcript.
    """
    if not chunk_results:
        return ""

    # Sort by index to guarantee original order.
    ordered = sorted(chunk_results, key=lambda r: r["index"])

    merged_parts: list[str] = []
    prev_tail: str = ""

    for result in ordered:
        text = (result.get("text") or "").strip()
        if not text:
            continue

        # Simple dedup: strip leading text that matches the end of prev_tail.
        # Split into sentences crudely to avoid losing words.
        sentences = _split_sentences(text)
        if not sentences:
            continue

        # Determine how many leading sentences overlap with prev_tail.
        skip = 0
        for i, sent in enumerate(sentences):
            if prev_tail and _sentence_overlaps(prev_tail, sent):
                skip = i + 1
            else:
                break

        new_sentences = sentences[skip:]
        if new_sentences:
            merged_parts.append(" ".join(new_sentences))
            prev_tail = " ".join(merged_parts[-3:]) if merged_parts else ""

    return " ".join(merged_parts).strip()


def _split_sentences(text: str) -> list[str]:
    """Crude sentence splitter (periods, exclamation, question marks)."""
    import re

    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def _sentence_overlaps(tail: str, sentence: str) -> bool:
    """Return True if ``sentence`` appears to duplicate content already in ``tail``."""
    if not tail or not sentence:
        return False
    tail_words = set(tail.lower().split())
    sent_words = sentence.lower().split()
    if not sent_words:
        return False
    overlap = sum(1 for w in sent_words if w in tail_words)
    return overlap >= max(1, len(sent_words) * 0.75)


def cleanup_temp_dir(temp_dir: Path | str) -> None:
    """Remove a temporary directory and all its contents, ignoring errors."""
    path = Path(temp_dir)
    if not path.exists():
        return
    try:
        for child in path.iterdir():
            try:
                if child.is_file() or child.is_symlink():
                    child.unlink()
                elif child.is_dir():
                    cleanup_temp_dir(child)
            except OSError:
                pass
        path.rmdir()
    except OSError:
        pass
