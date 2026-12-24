"""Video frame extraction and OCR for text-on-screen content.

Extracts key frames from video files and runs OCR to capture text
visible on screen (TikTok slideshows, silent videos, presentations, etc.).
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()


@dataclass
class OCRResult:
    """Result of OCR on a single frame."""

    frame_index: int
    timestamp_seconds: float
    text: str
    confidence: float | None = None


@dataclass
class VideoOCRResult:
    """Aggregated OCR result for a video."""

    frames_processed: int
    frames_with_text: int
    combined_text: str
    frame_results: list[OCRResult]


# ---------------------------------------------------------------------------
# Frame extraction
# ---------------------------------------------------------------------------


def _ffprobe_duration(path: Path) -> float:
    """Return video duration in seconds using ffprobe."""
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
            raise RuntimeError(f"ffprobe failed: {result.stderr.strip()[:300]}")
        return float(result.stdout.strip() or "0")
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError) as exc:
        raise RuntimeError(f"ffprobe error: {exc}") from exc


def _extract_key_frames(
    video_path: Path,
    output_dir: Path,
    max_frames: int = 20,
    min_interval_seconds: float = 2.0,
) -> list[tuple[int, float, Path]]:
    """Extract key frames from video using ffmpeg scene detection + interval fallback.

    Returns list of (frame_index, timestamp_seconds, frame_path).
    """
    duration = _ffprobe_duration(video_path)
    if duration <= 0:
        return []

    frames: list[tuple[int, float, Path]] = []
    frame_index = 0

    # Strategy 1: Scene change detection (good for slideshows)
    # Use select='gt(scene,0.3)' to detect significant visual changes
    scene_frames_dir = output_dir / "scene"
    scene_frames_dir.mkdir(parents=True, exist_ok=True)

    try:
        result = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(video_path),
                "-vf",
                "select='gt(scene,0.3)',showinfo",
                "-vsync",
                "vfr",
                "-q:v",
                "2",
                str(scene_frames_dir / "scene_%04d.jpg"),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )

        # Parse showinfo output for timestamps
        if result.returncode == 0:
            for line in result.stderr.splitlines():
                if "pts_time:" in line:
                    # pts_time:12.34 format
                    import re

                    m = re.search(r"pts_time:([\d.]+)", line)
                    if m:
                        ts = float(m.group(1))
                        frame_path = scene_frames_dir / f"scene_{frame_index:04d}.jpg"
                        if frame_path.exists():
                            frames.append((frame_index, ts, frame_path))
                            frame_index += 1
                            if len(frames) >= max_frames:
                                break
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        logger.warning("Scene detection failed, falling back to interval sampling: %s", exc)

    # Strategy 2: Interval sampling (fallback or supplement)
    if len(frames) < max_frames:
        interval = max(min_interval_seconds, duration / max_frames)
        interval_dir = output_dir / "interval"
        interval_dir.mkdir(parents=True, exist_ok=True)

        ts = 0.0
        while ts < duration and len(frames) < max_frames:
            frame_path = interval_dir / f"interval_{frame_index:04d}.jpg"
            try:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-ss",
                        f"{ts:.3f}",
                        "-i",
                        str(video_path),
                        "-frames:v",
                        "1",
                        "-q:v",
                        "2",
                        str(frame_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if frame_path.exists() and frame_path.stat().st_size > 0:
                    frames.append((frame_index, ts, frame_path))
                    frame_index += 1
            except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
                logger.warning("Interval frame extraction failed at %.1fs: %s", ts, exc)
            ts += interval

    # Deduplicate by timestamp (keep first occurrence)
    seen_ts = set()
    unique_frames = []
    for idx, ts, path in frames:
        ts_rounded = round(ts, 1)
        if ts_rounded not in seen_ts:
            seen_ts.add(ts_rounded)
            unique_frames.append((idx, ts, path))

    logger.info(
        "Extracted %d unique frames from video (duration=%.1fs)",
        len(unique_frames),
        duration,
    )
    return unique_frames


# ---------------------------------------------------------------------------
# OCR backends
# ---------------------------------------------------------------------------


async def _ocr_tesseract(image_path: Path) -> tuple[str, float | None]:
    """Run Tesseract OCR on an image."""
    try:
        # Use pytesseract if available, otherwise CLI
        import pytesseract
        from PIL import Image

        img = Image.open(image_path)
        # Get detailed output with confidence
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT, lang="rus+eng")
        texts = []
        confidences = []
        for i, text in enumerate(data["text"]):
            if text.strip():
                texts.append(text.strip())
                try:
                    conf = int(data["conf"][i])
                    if conf > 0:
                        confidences.append(conf)
                except (ValueError, IndexError):
                    pass
        combined = " ".join(texts)
        avg_conf = sum(confidences) / len(confidences) if confidences else None
        return combined, avg_conf
    except ImportError:
        # Fallback to CLI
        try:
            result = subprocess.run(
                ["tesseract", str(image_path), "stdout", "-l", "rus+eng", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                return result.stdout.strip(), None
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
    return "", None


async def _ocr_paddleocr(image_path: Path) -> tuple[str, float | None]:
    """Run PaddleOCR on an image (more accurate for Russian)."""
    try:
        from paddleocr import PaddleOCR

        # Initialize once per process (heavy)
        ocr = PaddleOCR(
            use_angle_cls=True,
            lang="ru",
            use_gpu=False,
            show_log=False,
        )
        result = ocr.ocr(str(image_path), cls=True)
        texts = []
        confidences = []
        if result and result[0]:
            for line in result[0]:
                if line and len(line) >= 2:
                    text = line[1][0]
                    conf = line[1][1]
                    if text.strip():
                        texts.append(text.strip())
                        confidences.append(conf)
        combined = " ".join(texts)
        avg_conf = sum(confidences) / len(confidences) if confidences else None
        return combined, avg_conf
    except ImportError:
        logger.debug("PaddleOCR not installed")
    except Exception as exc:  # noqa: BLE001
        logger.warning("PaddleOCR failed: %s", exc)
    return "", None


async def _ocr_vision_api(image_path: Path, provider) -> tuple[str, float | None]:
    """Run OCR via vision-capable AI provider (GPT-4V, Gemini, etc.)."""
    # Upload image to a temporary accessible URL or use base64
    # For now, use the provider's extract_from_image if it supports vision
    try:
        import base64

        with open(image_path, "rb") as f:
            img_b64 = base64.b64encode(f.read()).decode("ascii")
        data_url = f"data:image/jpeg;base64,{img_b64}"

        prompt = (
            "Extract ALL visible text from this image. This is a frame from a video. "
            "Return ONLY the extracted text, preserving line breaks. "
            "If no text is visible, return empty string."
        )
        card = await provider.extract_from_image(data_url, prompt)
        if card and card.description:
            return card.description, None
    except Exception as exc:  # noqa: BLE001
        logger.warning("Vision API OCR failed: %s", exc)
    return "", None


# ---------------------------------------------------------------------------
# Main OCR pipeline
# ---------------------------------------------------------------------------


async def run_video_ocr(
    video_path: Path | str,
    provider=None,
    max_frames: int | None = None,
) -> VideoOCRResult:
    """Extract frames from video and run OCR on each.

    Args:
        video_path: Path to video file (mp4, etc.)
        provider: Optional AI provider with vision capability
        max_frames: Maximum frames to process (default from settings)

    Returns:
        VideoOCRResult with combined text and per-frame details
    """
    video_path = Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"Video not found: {video_path}")

    max_frames = max_frames or settings.VIDEO_OCR_MAX_FRAMES

    # Create temp directory for frames
    with tempfile.TemporaryDirectory(prefix="paios-video-ocr-") as tmp_dir:
        tmp_path = Path(tmp_dir)

        # Extract key frames
        frames = _extract_key_frames(video_path, tmp_path, max_frames=max_frames)
        if not frames:
            logger.warning("No frames extracted from %s", video_path)
            return VideoOCRResult(0, 0, "", [])

        # Choose OCR backend
        # Priority: Vision API (if provider) > PaddleOCR > Tesseract
        ocr_func = None
        if provider and hasattr(provider, "extract_from_image"):
            ocr_func = lambda p: _ocr_vision_api(p, provider)
        else:
            # Try PaddleOCR first (better for Russian), then Tesseract
            try:
                import paddleocr  # noqa: F401
                ocr_func = _ocr_paddleocr
            except ImportError:
                ocr_func = _ocr_tesseract

        # Process frames with bounded concurrency
        semaphore = asyncio.Semaphore(settings.VIDEO_OCR_MAX_CONCURRENT)

        async def process_frame(idx: int, ts: float, frame_path: Path) -> OCRResult:
            async with semaphore:
                text, conf = await ocr_func(frame_path)
                return OCRResult(
                    frame_index=idx,
                    timestamp_seconds=ts,
                    text=text,
                    confidence=conf,
                )

        tasks = [process_frame(idx, ts, p) for idx, ts, p in frames]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        frame_results: list[OCRResult] = []
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                logger.warning("Frame %d OCR failed: %s", i, r)
                frame_results.append(
                    OCRResult(
                        frame_index=i,
                        timestamp_seconds=frames[i][1],
                        text="",
                    )
                )
            else:
                frame_results.append(r)

        # Combine text from frames with text
        frames_with_text = [r for r in frame_results if r.text.strip()]
        combined_parts = []
        for r in frames_with_text:
            combined_parts.append(f"[{r.timestamp_seconds:.1f}s] {r.text}")

        combined_text = "\n\n".join(combined_parts)

        logger.info(
            "Video OCR complete: %d/%d frames had text, total chars=%d",
            len(frames_with_text),
            len(frame_results),
            len(combined_text),
        )

        return VideoOCRResult(
            frames_processed=len(frame_results),
            frames_with_text=len(frames_with_text),
            combined_text=combined_text,
            frame_results=frame_results,
        )


# ---------------------------------------------------------------------------
# Convenience: run OCR on already-downloaded video
# ---------------------------------------------------------------------------


async def ocr_video_from_capture(
    capture,
    session,
    provider=None,
) -> VideoOCRResult:
    """Run OCR on a video capture's downloaded video file.

    The capture must have been through the download stage (video file exists).
    """
    from app.config import get_settings
    from app.services.video_extraction import download_video

    settings = get_settings()

    # Download video (not just audio) if not already present
    # VideoProcessingService downloads audio-only; we need the full video for frames
    cap_dt = capture.captured_at
    year = cap_dt.strftime("%Y")
    month = cap_dt.strftime("%m")
    rel_dir = Path(settings.CAPTURE_STORAGE_DIR) / year / month
    video_path = rel_dir / f"{capture.uuid}.mp4"

    if not video_path.exists():
        logger.info("Downloading video for OCR: %s", capture.video_url)
        dl = await download_video(capture.video_url, video_path, platform=capture.video_platform)
        video_path = Path(dl["path"])

    return await run_video_ocr(video_path, provider=provider)