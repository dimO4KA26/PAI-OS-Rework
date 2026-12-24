"""Video link processing pipeline for Personal AI OS.

End-to-end flow for a text capture whose text_content contains a video URL:

    register (source="video", status=pending)
        → video_extracting   (yt-dlp metadata: id, title, duration, thumbnail, description, tags)
        → video_downloading  (audio-only download via yt-dlp + ffmpeg)
        → video_transcribing (chunked transcription, bounded concurrency,
                               primary + fallback provider)
        → video_ocr          (frame extraction + OCR for text-on-screen)
        → video_summarizing  (AI short title + summary from transcript + OCR + metadata)
        → creating           (Entry card with link + thumbnail)
        → completed

All failures are classified and stored on the capture; the capture is never
silently discarded. Duplicate URLs are detected by normalized URL and by
platform video id.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import select

from app.ai.provider import AIProvider, _parse_json_content, create_ai_provider
from app.config import get_settings
from app.core.time import utcnow
from app.db.models import Capture, CaptureSource, CaptureStatus, Entry
from app.db.repositories.captures import CaptureEntityLinkRepository, CaptureRepository
from app.db.repositories.entries import EntryRepository
from app.services.action_log import ActionLogService
from app.services.entries import EntriesService
from app.services.video_audio import (
    AudioPrepError,
    AudioPrepResult,
    cleanup_temp_dir,
    merge_transcripts,
    prepare_audio_for_transcription,
)
from app.services.video_extraction import (
    ERROR_AUTH_REQUIRED,
    ERROR_EXTRACTION_FAILURE,
    ERROR_INVALID_URL,
    ERROR_RESOURCE_LIMIT,
    ERROR_SSRF_BLOCKED,
    ERROR_TRANSIENT,
    ERROR_UNSUPPORTED_PLATFORM,
    ERROR_VIDEO_UNAVAILABLE,
    ERROR_YTDLP_UPDATE_FAILURE,
    VideoExtractionError,
    download_video,
    extract_video_info,
)
from app.services.video_ocr import VideoOCRResult, run_video_ocr
from app.services.video_thumbnail import download_thumbnail, thumbnail_entry_image_url

logger = logging.getLogger(__name__)

settings = get_settings()

def _normalize_url(url: str) -> str:
    """Normalize a video URL for deduplication (strip tracking params, fragments)."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return url.strip()
    # Drop fragment and common tracking query keys.
    drop_params = {
        "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
        "fbclid", "igshid", "si", "share", "source",
    }
    kept = [(k, v) for k, v in parse_qsl(parsed.query) if k not in drop_params]
    # Rebuild query preserving order.
    new_query = urlencode(kept)
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", new_query, ""))


def _resolve_capture_audio_path(original_path: str) -> Path:
    """Resolve a stored capture audio path against CAPTURE_STORAGE_DIR.

    Handles both the current format (path relative to CAPTURE_STORAGE_DIR, e.g.
    ``2026/12/<uuid>.audio.mp3``) and legacy rows written before the fix, where
    the stored value already started with ``data/captures/`` (double-prefixed).
    """
    base = Path(settings.CAPTURE_STORAGE_DIR)
    p = Path(original_path)
    if p.is_absolute():
        return p
    candidate = base / p
    if candidate.exists():
        return candidate
    # Legacy format: stored path already included the storage prefix.
    try:
        rel = p.relative_to(base)
    except ValueError:
        return candidate
    legacy = base / rel
    if legacy.exists():
        return legacy
    return candidate


# ---------------------------------------------------------------------------
# Result container
# ---------------------------------------------------------------------------

@dataclass
class VideoProcessResult:
    capture_id: int
    status: str
    entry_id: int | None = None
    error_code: str | None = None
    error_message: str | None = None


# ---------------------------------------------------------------------------
# Main service
# ---------------------------------------------------------------------------

class VideoProcessingService:
    """Processes a single video-link capture through the full pipeline."""

    def __init__(self, session):
        self.session = session
        self.capture_repo = CaptureRepository(session)
        self.entry_repo = EntryRepository(session)
        self.link_repo = CaptureEntityLinkRepository(session)
        self.action_log = ActionLogService(session)
        self.entries_service = EntriesService(session)
        self.settings = get_settings()

        # Primary AI provider (already configured in the project).
        self.primary_provider: AIProvider | None = create_ai_provider()

        # Fallback provider (optional, configured via env).
        self.fallback_provider: AIProvider | None = None
        if settings.video_fallback_configured:
            try:
                self.fallback_provider = create_ai_provider()
                # Override with fallback credentials by re-constructing manually.
                from app.ai.provider import OpenAICompatibleProvider
                self.fallback_provider = OpenAICompatibleProvider(
                    api_key=settings.video_fallback_api_key(),
                    base_url=settings.VIDEO_FALLBACK_BASE_URL,
                    model=settings.VIDEO_FALLBACK_MODEL or settings.ai_model,
                    timeout=settings.VIDEO_FALLBACK_TIMEOUT_SECONDS,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Fallback provider could not be created: %s", exc)
                self.fallback_provider = None

    # ── public entry point ──────────────────────────────────────────────

    async def process_video_capture(self, capture_id: int) -> Capture | None:
        capture = await self.capture_repo.get_by_id(capture_id)
        if not capture:
            logger.error("Video capture %d not found", capture_id)
            return None

        if capture.status in (CaptureStatus.COMPLETED.value, CaptureStatus.ARCHIVED.value):
            logger.info("Video capture %s already completed", capture.uuid)
            return capture

        # Ensure we have a video URL to work with.
        if not capture.video_url:
            await self._fail(capture, ERROR_EXTRACTION_FAILURE, "No video URL on capture")
            return capture

        # First-time "received" notification (best-effort). Sent only for a fresh
        # pending capture — never on resume/retry (e.g. video_retrying or any
        # intermediate status after a worker crash), so there are no duplicates.
        if (
            capture.status == CaptureStatus.PENDING.value
            and capture.retry_count == 0
            and capture.processing_started_at is None
        ):
            await self._notify_video_received(capture)

        try:
            # A retrying capture resumes at the stage where it failed instead of
            # starting over from scratch.
            if capture.status == CaptureStatus.VIDEO_RETRYING.value:
                await self._resume_retrying_capture(capture)

            # Stage 1: extract metadata via yt-dlp.
            if capture.status == CaptureStatus.PENDING.value:
                await self._set_status(capture, CaptureStatus.VIDEO_EXTRACTING.value)
                info = await extract_video_info(capture.video_url)

                # Deduplication: if this video already has a completed capture,
                # link to it and finish.
                existing = await self._find_existing_video_capture(
                    info.platform, info.external_id, capture.video_url
                )
                if existing and existing.id != capture.id:
                    logger.info(
                        "Video %s already processed as capture %d — deduplicating",
                        info.external_id,
                        existing.id,
                    )
                    await self._complete_duplicate(capture, existing)
                    return capture

                # Store metadata.
                capture.video_platform = info.platform
                capture.video_external_id = info.external_id
                capture.video_title = info.title
                capture.video_duration_seconds = info.duration_seconds
                capture.thumbnail_url = info.thumbnail_url
                # Enhanced metadata for better summarization (use getattr for backward compat)
                capture.video_description = getattr(info, "description", None)
                if getattr(info, "tags", None):
                    import json
                    capture.video_tags = json.dumps(info.tags, ensure_ascii=False)
                capture.video_comment_count = getattr(info, "comment_count", None)
                capture.video_like_count = getattr(info, "like_count", None)
                capture.video_upload_date = getattr(info, "upload_date", None)
                capture.source = CaptureSource.VIDEO.value
                # Cache the thumbnail locally (compressed) so the preview stays
                # available after the platform CDN URL expires and takes little
                # disk space.
                if info.thumbnail_url:
                    try:
                        local_thumb = await download_thumbnail(
                            info.thumbnail_url,
                            Path(self.settings.VIDEO_THUMBNAIL_DIR),
                            f"{capture.uuid}.jpg",
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Thumbnail download failed: %s", exc)
                        local_thumb = None
                    if local_thumb is not None:
                        capture.thumbnail_url = str(local_thumb)
                await self.session.flush()

            # Stage 2: download audio.
            if capture.status == CaptureStatus.VIDEO_EXTRACTING.value:
                await self._set_status(capture, CaptureStatus.VIDEO_DOWNLOADING.value)
                from app.services.video_extraction import download_audio

                cap_dt = capture.captured_at
                year = cap_dt.strftime("%Y")
                month = cap_dt.strftime("%m")
                rel_dir = Path(self.settings.CAPTURE_STORAGE_DIR) / year / month
                rel_dir.mkdir(parents=True, exist_ok=True)
                audio_path = rel_dir / f"{capture.uuid}.audio"

                dl = await download_audio(
                    capture.video_url,
                    audio_path,
                    platform=capture.video_platform,
                )
                # Store path relative to CAPTURE_STORAGE_DIR (like voice captures do),
                # since dl["path"] already starts with data/captures/...
                dl_path = Path(dl["path"])
                try:
                    capture.original_path = str(dl_path.relative_to(settings.CAPTURE_STORAGE_DIR))
                except ValueError:
                    capture.original_path = str(dl_path)
                capture.original_size = dl["size"]
                capture.original_filename = f"{capture.uuid}.mp3"
                capture.mime_type = "audio/mpeg"
                await self.session.flush()

            # Stage 3: transcribe (chunked if long).
            if capture.status == CaptureStatus.VIDEO_DOWNLOADING.value:
                await self._set_status(capture, CaptureStatus.VIDEO_TRANSCRIBING.value)
                transcript, provider_used = await self._transcribe_video(capture)
                capture.full_transcript = transcript
                capture.transcript_provider = provider_used
                capture.text_content = transcript  # reuse existing field for AI context
                await self.session.flush()

            # Stage 3.5: download full video for OCR (parallel-friendly, after audio is ready).
            # We download the video file here so OCR can run after transcription.
            if capture.status == CaptureStatus.VIDEO_TRANSCRIBING.value:
                await self._set_status(capture, CaptureStatus.VIDEO_OCR.value)
                cap_dt = capture.captured_at
                year = cap_dt.strftime("%Y")
                month = cap_dt.strftime("%m")
                rel_dir = Path(self.settings.CAPTURE_STORAGE_DIR) / year / month
                rel_dir.mkdir(parents=True, exist_ok=True)
                video_path = rel_dir / f"{capture.uuid}.mp4"

                try:
                    dl_vid = await download_video(
                        capture.video_url,
                        video_path,
                        platform=capture.video_platform,
                    )
                    dl_vid_path = Path(dl_vid["path"])
                    try:
                        capture.video_path = str(dl_vid_path.relative_to(settings.CAPTURE_STORAGE_DIR))
                    except ValueError:
                        capture.video_path = str(dl_vid_path)
                    await self.session.flush()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Video download for OCR failed (will skip OCR): %s", exc)
                    capture.video_path = None
                    await self.session.flush()

            # Stage 4: OCR - extract text from video frames.
            if capture.status == CaptureStatus.VIDEO_OCR.value:
                # Use primary provider for vision OCR if available
                ocr_provider = self.primary_provider
                if ocr_provider and not hasattr(ocr_provider, "extract_from_image"):
                    ocr_provider = None  # Provider doesn't support vision
                ocr_result: VideoOCRResult | None = None
                if capture.video_path:
                    video_file = _resolve_capture_audio_path(capture.video_path)
                    if video_file.exists():
                        try:
                            ocr_result = await run_video_ocr(video_file, provider=ocr_provider)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("Video OCR failed: %s", exc)
                if ocr_result:
                    capture.ocr_text = ocr_result.combined_text
                    capture.ocr_frames_processed = ocr_result.frames_processed
                    capture.ocr_frames_with_text = ocr_result.frames_with_text
                else:
                    capture.ocr_text = ""
                    capture.ocr_frames_processed = 0
                    capture.ocr_frames_with_text = 0
                await self.session.flush()

            # Stage 5: summarize (AI short title + summary from transcript + OCR + metadata).
            if capture.status == CaptureStatus.VIDEO_OCR.value:
                await self._set_status(capture, CaptureStatus.VIDEO_SUMMARIZING.value)
                ai_title, ai_summary = await self._summarize_video(capture)
                capture.ai_title = ai_title
                capture.ai_summary = ai_summary
                await self.session.flush()

            # Stage 5: create Entry card.
            if capture.status == CaptureStatus.VIDEO_SUMMARIZING.value:
                entry = await self._create_video_entry(capture)
                await self._link_capture_to_entry(capture.id, entry.id)
                capture.status = CaptureStatus.COMPLETED.value
                capture.processing_completed_at = utcnow()
                await self.session.flush()
                logger.info("Video capture %s completed → entry %d", capture.uuid, entry.id)
                await self._notify_video_ready(capture, entry)

        except VideoExtractionError as exc:
            await self._classify_and_fail(capture, exc)
        except AudioPrepError as exc:
            await self._fail(capture, ERROR_RESOURCE_LIMIT, str(exc))
        except Exception as exc:
            logger.exception("Unexpected error processing video capture %s", capture.uuid)
            await self._fail(capture, ERROR_EXTRACTION_FAILURE, str(exc))

        await self.session.flush()
        return capture

    # ── stages ──────────────────────────────────────────────────────────

    async def _resume_retrying_capture(self, capture: Capture) -> None:
        """Map a ``video_retrying`` capture to the stage where it failed."""
        if not capture.video_external_id or not capture.video_title:
            await self._set_status(capture, CaptureStatus.PENDING.value)
            return

        if capture.original_path:
            audio_path = _resolve_capture_audio_path(capture.original_path)
            if audio_path.exists():
                # Repair legacy double-prefixed paths in place.
                try:
                    capture.original_path = str(
                        audio_path.relative_to(Path(self.settings.CAPTURE_STORAGE_DIR))
                    )
                except ValueError:
                    pass
            else:
                # Downloaded audio was removed; re-download it.
                capture.original_path = None

        if not capture.original_path:
            await self._set_status(capture, CaptureStatus.VIDEO_EXTRACTING.value)
        elif not capture.full_transcript:
            await self._set_status(capture, CaptureStatus.VIDEO_DOWNLOADING.value)
        elif capture.ocr_text is None and capture.video_path is None:
            # OCR stage not attempted yet (no video downloaded for OCR)
            await self._set_status(capture, CaptureStatus.VIDEO_TRANSCRIBING.value)
        elif capture.ocr_text is None:
            # Video downloaded but OCR not run
            await self._set_status(capture, CaptureStatus.VIDEO_OCR.value)
        elif not capture.ai_summary:
            await self._set_status(capture, CaptureStatus.VIDEO_SUMMARIZING.value)
        else:
            await self._set_status(capture, CaptureStatus.VIDEO_SUMMARIZING.value)

    async def _transcribe_video(self, capture: Capture) -> tuple[str, str]:
        """Transcribe video audio, chunking long files. Returns (transcript, provider)."""
        if not capture.original_path:
            raise AudioPrepError("No audio path stored on capture")
        audio_path = _resolve_capture_audio_path(capture.original_path)
        if not audio_path.exists():
            raise AudioPrepError(f"Audio file not found: {audio_path}")
        # Normalize legacy paths so future retries use the canonical relative form.
        try:
            capture.original_path = str(
                audio_path.relative_to(Path(self.settings.CAPTURE_STORAGE_DIR))
            )
        except ValueError:
            pass

        prep: AudioPrepResult = await prepare_audio_for_transcription(audio_path)
        try:
            chunk_results = await self._transcribe_chunks(prep.chunks, capture)
            transcript = merge_transcripts(chunk_results)
            provider = chunk_results[0].get("provider", "unknown") if chunk_results else "none"
            if not transcript.strip():
                raise VideoExtractionError(ERROR_TRANSIENT, "Transcription returned empty result")
            return transcript, provider
        finally:
            cleanup_temp_dir(prep.temp_dir)

    async def _transcribe_chunks(
        self, chunks, capture: Capture
    ) -> list[dict[str, Any]]:
        """Transcribe all chunks with bounded concurrency, primary + fallback."""
        semaphore = asyncio.Semaphore(settings.VIDEO_MAX_CONCURRENT_CHUNKS)

        async def _transcribe_one(path: str) -> str | None:
            # Try primary provider first.
            text = await self._try_provider(self.primary_provider, path, capture)
            if text is not None:
                return text
            # Fallback.
            if self.fallback_provider is not None:
                logger.info("Primary provider failed, trying fallback for chunk")
                text = await self._try_provider(self.fallback_provider, path, capture)
                if text is not None:
                    return text
            return None

        tasks = [
            asyncio.create_task(self._wrap_chunk(chunk, _transcribe_one, semaphore))
            for chunk in chunks
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        merged: list[dict[str, Any]] = []
        for i, r in enumerate(results):
            if isinstance(r, Exception):
                logger.warning("Chunk %d raised exception: %s", i, r)
                merged.append({"index": i, "start_seconds": chunks[i].start_seconds,
                               "end_seconds": chunks[i].end_seconds, "text": "", "success": False,
                               "provider": "none"})
            else:
                merged.append(r)
        return merged

    async def _wrap_chunk(
        self, chunk, fn, semaphore: asyncio.Semaphore
    ) -> dict[str, Any]:
        async with semaphore:
            text = await fn(str(chunk.path))
            # Determine which provider succeeded by trying primary then fallback.
            provider = "primary"
            if text is None and self.fallback_provider is not None:
                provider = "fallback"
            return {
                "index": chunk.index,
                "start_seconds": chunk.start_seconds,
                "end_seconds": chunk.end_seconds,
                "text": text or "",
                "success": bool(text),
                "provider": provider,
            }

    async def _try_provider(self, provider: AIProvider | None, path: str, capture: Capture) -> str | None:
        """Try to transcribe with a single provider; None on failure."""
        if provider is None:
            return None
        try:
            text = await provider.transcribe_audio(path)
            return text
        except Exception as exc:  # noqa: BLE001
            logger.warning("Provider %s transcription failed: %s", type(provider).__name__, exc)
            return None

    async def _summarize_video(self, capture: Capture) -> tuple[str, str]:
        """Generate short title and summary from transcript + OCR + metadata via AI."""
        transcript = capture.full_transcript or capture.text_content or ""
        ocr_text = capture.ocr_text or ""
        
        # Build metadata context for the AI
        metadata_parts = []
        if capture.video_title:
            metadata_parts.append(f"Название: {capture.video_title}")
        if capture.video_description:
            metadata_parts.append(f"Описание: {capture.video_description[:2000]}")
        if capture.video_tags:
            import json
            try:
                tags = json.loads(capture.video_tags)
                if tags:
                    metadata_parts.append(f"Теги: {', '.join(tags[:20])}")
            except (json.JSONDecodeError, TypeError):
                pass
        if capture.video_upload_date:
            metadata_parts.append(f"Дата загрузки: {capture.video_upload_date[:4]}-{capture.video_upload_date[4:6]}-{capture.video_upload_date[6:8]}")
        if capture.video_like_count is not None:
            metadata_parts.append(f"Лайков: {capture.video_like_count}")
        if capture.video_comment_count is not None:
            metadata_parts.append(f"Комментариев: {capture.video_comment_count}")
        if capture.video_duration_seconds:
            minutes = capture.video_duration_seconds // 60
            seconds = capture.video_duration_seconds % 60
            metadata_parts.append(f"Длительность: {minutes}:{seconds:02d}")
        
        metadata_context = "\n".join(metadata_parts) if metadata_parts else ""
        
        # Build combined content for summarization
        content_parts = []
        if metadata_context:
            content_parts.append(f"МЕТАДАННЫЕ ВИДЕО:\n{metadata_context}")
        if transcript.strip():
            content_parts.append(f"ТРАНСКРИПЦИЯ (аудио):\n{transcript[:10000]}")
        if ocr_text.strip():
            content_parts.append(f"ТЕКСТ С ЭКРАНА (OCR):\n{ocr_text[:5000]}")
        
        combined_content = "\n\n".join(content_parts)
        
        if not combined_content.strip():
            raise ValueError("No content to summarize (no transcript, no OCR, no metadata)")

        prompt = (
            "Вы проанализировали видео. На основе предоставленных данных ниже "
            "создайте КАРТОЧКУ ВИДЕО в формате JSON:\n"
            "1. \"title\": короткое название видео (2-5 слов, по-русски)\n"
            "2. \"summary\": краткая выжимка основных идей (3-5 предложений)\n"
            "Верните ТОЛЬКО JSON: {\"title\": \"...\", \"summary\": \"...\"}\n\n"
            f"{combined_content}"
        )

        from app.schemas.ai import AIProviderRequest

        provider = self.primary_provider or self.fallback_provider
        if provider is None:
            raise VideoExtractionError(ERROR_EXTRACTION_FAILURE, "No AI provider available for summarization")

        try:
            request = AIProviderRequest(
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=1500,
            )
            response = await provider.chat_completion(request)
            content = response.content or ""
            data = _parse_json_content(content)
            if not isinstance(data, dict):
                raise ValueError("AI summary response is not a JSON object")
            title = str(data.get("title", "") or "").strip()[:200]
            summary = str(data.get("summary", "") or "").strip()
            if not title:
                title = capture.video_title or "Видео"
            if not summary:
                summary = transcript[:300] if transcript.strip() else (ocr_text[:300] if ocr_text.strip() else "Видео без текстового контента")
            return title, summary
        except VideoExtractionError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("AI summarization failed: %s", exc)
            # Fallback: use original title and transcript/OCR prefix as summary.
            fallback = transcript[:500] if transcript.strip() else (ocr_text[:500] if ocr_text.strip() else "Видео без текстового контента")
            return capture.video_title or "Видео", fallback

    async def _create_video_entry(self, capture: Capture) -> Entry:
        """Create an Entry card for the processed video."""
        title = capture.ai_title or capture.video_title or "Видео"
        summary = capture.ai_summary or ""
        transcript = capture.full_transcript or ""
        ocr_text = capture.ocr_text or ""

        description = summary or transcript[:400]
        if transcript and not summary:
            description = f"{transcript[:300]}…"

        # If the thumbnail was not cached during extraction (e.g. the capture
        # resumed from an earlier stage), fetch and compress it now. Any
        # failure keeps the remote URL as fallback.
        if capture.thumbnail_url and capture.thumbnail_url.startswith(("http://", "https://")):
            try:
                local_thumb = await download_thumbnail(
                    capture.thumbnail_url,
                    Path(self.settings.VIDEO_THUMBNAIL_DIR),
                    f"{capture.uuid}.jpg",
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Thumbnail download failed for capture %s: %s", capture.uuid, exc)
                local_thumb = None
            if local_thumb is not None:
                capture.thumbnail_url = str(local_thumb)

        # Build enhanced details with all metadata and OCR results
        details: dict[str, Any] = {
            "video_url": capture.video_url,
            "platform": capture.video_platform,
            "external_id": capture.video_external_id,
            "video_duration_seconds": capture.video_duration_seconds,
            "thumbnail_url": capture.thumbnail_url,
            "transcript_provider": capture.transcript_provider,
            "full_transcript_length": len(transcript),
            "ocr_frames_processed": capture.ocr_frames_processed,
            "ocr_frames_with_text": capture.ocr_frames_with_text,
            "has_ocr_text": bool(ocr_text.strip()),
        }
        if capture.video_title:
            details["original_title"] = capture.video_title
        if capture.video_description:
            details["video_description"] = capture.video_description[:3000]
        if capture.video_tags:
            import json
            try:
                details["video_tags"] = json.loads(capture.video_tags)
            except (json.JSONDecodeError, TypeError):
                pass
        if capture.video_comment_count is not None:
            details["video_comment_count"] = capture.video_comment_count
        if capture.video_like_count is not None:
            details["video_like_count"] = capture.video_like_count
        if capture.video_upload_date:
            details["video_upload_date"] = capture.video_upload_date
        if capture.video_path:
            details["video_path"] = capture.video_path
        if ocr_text.strip():
            details["ocr_text"] = ocr_text[:2000]  # Truncate for storage

        # Local thumbnails are served from /media/thumbnails/<file>; remote URLs
        # are used as-is when the local download failed.
        image_url = thumbnail_entry_image_url(capture.thumbnail_url)

        entry = await self.entry_repo.create(
            user_id=capture.user_id,
            type="Video",
            title=title,
            description=description,
            priority=2,
            source="capture",
            source_url=capture.video_url,
            image_url=image_url,
            tags_json=["video", capture.video_platform or "unknown", "capture"],
            details_json=details,
            personal_notes=None,
            confidence=0.9,
            needs_ai_processing=False,
            raw_input=capture.video_url,
        )

        async with self.action_log.action_group(actor="ai") as ctx:
            ctx.log("create", "entry", entry.id, None, entry.to_dict())

        return entry

    async def _link_capture_to_entry(self, capture_id: int, entry_id: int) -> None:
        from app.db.repositories.captures import CaptureEntityLinkRepository
        link_repo = CaptureEntityLinkRepository(self.session)
        await link_repo.create_link(capture_id, "entry", entry_id, 0.9)

    # ── helpers ─────────────────────────────────────────────────────────

    async def _set_status(self, capture: Capture, status: str) -> None:
        capture.status = status
        capture.error_message = None
        capture.updated_at = utcnow()
        if status in (CaptureStatus.VIDEO_EXTRACTING.value, CaptureStatus.VIDEO_DOWNLOADING.value,
                      CaptureStatus.VIDEO_TRANSCRIBING.value, CaptureStatus.VIDEO_SUMMARIZING.value):
            capture.processing_started_at = utcnow()
        await self.session.flush()

    # ── Telegram notifications (best-effort, never break the pipeline) ───

    async def _notify_telegram(self, text: str) -> None:
        """Send a best-effort Telegram message to the owner.

        The bot may be unavailable (tests/CLI) — any failure is logged and
        swallowed so a notification problem never breaks the video pipeline.
        """
        try:
            from app.bot.loader import get_bot

            bot = get_bot()
            await bot.send_message(self.settings.OWNER_TELEGRAM_ID, text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Telegram video notification not sent: %s", exc)

    async def _notify_video_received(self, capture: Capture) -> None:
        """Notify the owner that a video link was received (first try only)."""
        await self._notify_telegram(
            "🎬 Видео получено — скачиваю и расшифровываю…\n" + escape(capture.video_url)
        )

    async def _notify_video_ready(self, capture: Capture, entry: Entry) -> None:
        """Notify the owner that the video card is ready (sent once)."""
        title = escape(entry.title or "Видео")
        summary = " ".join((capture.ai_summary or entry.description or "").split())
        if len(summary) > 200:
            summary = summary[:200].rstrip() + "…"
        parts = [f"✅ Карточка готова: <b>{title}</b>"]
        if summary:
            parts.append(f"<i>{escape(summary)}</i>")
        if capture.video_url:
            parts.append(escape(capture.video_url))
        if entry.image_url:
            parts.append(escape(entry.image_url))
        await self._notify_telegram("\n".join(parts))

    @staticmethod
    def _human_video_error(reason: str | None, error_code: str | None = None) -> str:
        """Понятное человеку русское описание ошибки видео для Telegram.

        Полный английский текст yt-dlp сохраняется в capture.error_message и
        логах; пользователю шлём короткую подсказку только для типовых случаев.
        """
        text = (reason or "").lower()
        if "sign in to confirm" in text or "not a bot" in text or "login required" in text:
            return "YouTube требует проверку входа — cookies не приняты или устарели"
        if "requested format is not available" in text:
            return "Не удалось получить дорожку видео (YouTube не отдал форматы)"
        if error_code == ERROR_AUTH_REQUIRED:
            return "Нужна авторизацию на платформе — cookies устарели или не подходят"
        return reason or "неизвестная ошибка"

    async def _notify_video_error(self, capture: Capture, reason: str, error_code: str | None = None) -> None:
        """Notify the owner that video processing failed (terminal status only)."""
        safe_reason = escape(self._human_video_error(reason, error_code))
        await self._notify_telegram(f"⚠️ Видео не обработано: {safe_reason}")

    async def _fail(self, capture: Capture, error_code: str, message: str) -> None:
        capture.retry_count += 1
        capture.error_message = f"[{error_code}] {message}"
        terminal = capture.retry_count >= self.settings.CAPTURE_MAX_RETRIES
        if terminal:
            capture.status = CaptureStatus.FAILED.value
        else:
            capture.status = CaptureStatus.VIDEO_RETRYING.value
        capture.processing_completed_at = utcnow()
        await self.session.flush()
        logger.warning(
            "Video capture %s failed (%s): %s (retry %d/%d)",
            capture.uuid, error_code, message, capture.retry_count, self.settings.CAPTURE_MAX_RETRIES,
        )
        # Error notification only on terminal failure, never on intermediate
        # video_retrying (no spam).
        if terminal:
            await self._notify_video_error(capture, message, error_code)

    async def _classify_and_fail(self, capture: Capture, exc: VideoExtractionError) -> None:
        """Classify a VideoExtractionError and set a terminal or retryable status."""
        code = exc.error_code
        message = exc.message

        if code in (ERROR_UNSUPPORTED_PLATFORM, ERROR_INVALID_URL, ERROR_SSRF_BLOCKED):
            capture.status = CaptureStatus.VIDEO_REJECTED.value
            capture.error_message = f"[{code}] {message}"
            capture.processing_completed_at = utcnow()
            await self.session.flush()
            logger.info("Video capture %s rejected: %s", capture.uuid, message)
            await self._notify_video_error(capture, message, code)
            return

        if code in (ERROR_VIDEO_UNAVAILABLE, ERROR_AUTH_REQUIRED):
            capture.status = CaptureStatus.VIDEO_UNAVAILABLE.value
            capture.error_message = f"[{code}] {message}"
            capture.processing_completed_at = utcnow()
            await self.session.flush()
            logger.info("Video capture %s unavailable: %s", capture.uuid, message)
            await self._notify_video_error(capture, message, code)
            return

        if code == ERROR_YTDLP_UPDATE_FAILURE:
            # Preserve capture for retry; do not mark terminal.
            capture.retry_count += 1
            capture.error_message = f"[{code}] {message}"
            if capture.retry_count >= self.settings.CAPTURE_MAX_RETRIES:
                capture.status = CaptureStatus.FAILED.value
                await self._notify_video_error(capture, message, code)
            else:
                capture.status = CaptureStatus.VIDEO_RETRYING.value
            capture.processing_completed_at = utcnow()
            await self.session.flush()
            return

        # Transient / extraction failure → retryable.
        capture.retry_count += 1
        capture.error_message = f"[{code}] {message}"
        if capture.retry_count >= self.settings.CAPTURE_MAX_RETRIES:
            capture.status = CaptureStatus.FAILED.value
            await self._notify_video_error(capture, message, code)
        else:
            capture.status = CaptureStatus.VIDEO_RETRYING.value
        capture.processing_completed_at = utcnow()
        await self.session.flush()

    async def _complete_duplicate(self, capture: Capture, existing: Capture) -> None:
        """Mark this capture as a duplicate of an already-processed one."""
        capture.status = CaptureStatus.COMPLETED.value
        capture.error_message = f"Duplicate of video capture {existing.uuid} (id={existing.id})"
        capture.processing_completed_at = utcnow()
        await self.session.flush()
        # Best-effort: tell the owner which card already holds this video.
        try:
            links = await self.link_repo.get_links_for_capture(existing.id)
            for link in links or []:
                if link.entity_type == "entry":
                    await self._notify_telegram(
                        f"🔁 Это видео уже есть в карточке #{link.entity_id}"
                    )
                    break
        except Exception:  # noqa: BLE001
            logger.warning("Duplicate notification failed for capture %s", capture.uuid)

    async def _find_existing_video_capture(
        self, platform: str | None, external_id: str | None, video_url: str
    ) -> Capture | None:
        """Find a previously completed capture for the same video."""
        normalized = _normalize_url(video_url)

        # Try by platform + external id first.
        if platform and external_id:
            stmt = select(Capture).where(
                Capture.video_platform == platform,
                Capture.video_external_id == external_id,
                Capture.status == CaptureStatus.COMPLETED.value,
            )
            result = await self.session.execute(stmt)
            existing = result.scalar_one_or_none()
            if existing:
                return existing

        # Fallback: by normalized URL.
        stmt = select(Capture).where(
            Capture.video_url == normalized,
            Capture.status == CaptureStatus.COMPLETED.value,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
