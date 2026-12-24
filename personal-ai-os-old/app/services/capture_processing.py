"""Capture Processing Service - Handles the full capture pipeline."""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.provider import create_ai_provider
from app.ai.router import IntentRouter
from app.config import get_settings
from app.core.time import to_local, utcnow
from app.db.models import (
    Capture,
    CaptureSource,
    CaptureStatus,
    Device,
    Entry,
    Task,
    TaskStatus,
)
from app.db.repositories.captures import (
    CaptureEntityLinkRepository,
    CaptureProcessingRunRepository,
    CaptureRepository,
    DeviceRepository,
)
from app.db.repositories.entries import EntryRepository
from app.db.repositories.tasks import TaskRepository
from app.schemas.ai import ExtractedCard
from app.services.action_log import ActionLogService
from app.services.entries import EntriesService
from app.services.tasks import TaskService

logger = logging.getLogger(__name__)


class CaptureProcessingService:
    """Process captures through the full pipeline: transcribe → extract → validate → create → notify."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.capture_repo = CaptureRepository(session)
        self.device_repo = DeviceRepository(session)
        self.link_repo = CaptureEntityLinkRepository(session)
        self.run_repo = CaptureProcessingRunRepository(session)
        self.entry_repo = EntryRepository(session)
        self.task_repo = TaskRepository(session)
        self.action_log = ActionLogService(session)
        self.entries_service = EntriesService(session)
        self.tasks_service = TaskService(session)
        self.ai_provider = create_ai_provider()
        self.router = IntentRouter(self.ai_provider)
        self.settings = get_settings()

    async def register_capture(
        self,
        user_id: int,
        capture_uuid: str,
        source: str,
        captured_at: datetime,
        device_token: str | None = None,
        original_filename: str | None = None,
        text_content: str | None = None,
        mime_type: str | None = None,
        duration_seconds: float | None = None,
        video_url: str | None = None,
        video_platform: str | None = None,
        video_external_id: str | None = None,
    ) -> tuple[Capture, bool]:
        """
        Register a new capture (idempotent by UUID).
        Returns (capture, is_new).
        """
        # Check for existing capture with same UUID
        existing = await self.capture_repo.get_by_uuid(capture_uuid)
        if existing:
            logger.info("Capture %s already registered (id=%d)", capture_uuid, existing.id)
            return existing, False

        # Video URL dedup: the same video link under a different UUID is a
        # duplicate (captures.video_url has a unique partial index). Return the
        # existing capture instead of INSERTing and hitting IntegrityError.
        if video_url:
            existing_by_url = await self.capture_repo.get_by_video_url(video_url)
            if existing_by_url:
                logger.info(
                    "Video URL %s already registered as capture %d — returning existing",
                    video_url[:120],
                    existing_by_url.id,
                )
                return existing_by_url, False

        # Find device if token provided
        device_id = None
        if device_token:
            token_hash = hashlib.sha256(device_token.encode()).hexdigest()
            device = await self.device_repo.get_by_token_hash(token_hash)
            if device and device.is_active:
                device_id = device.id
            else:
                logger.warning("Device not found or inactive for token prefix %s", token_hash[:8])

        capture = Capture(
            user_id=user_id,
            uuid=capture_uuid,
            device_id=device_id,
            source=source,
            status=CaptureStatus.PENDING.value,
            captured_at=captured_at,
            original_filename=original_filename,
            mime_type=mime_type,
            duration_seconds=duration_seconds,
            text_content=text_content,
            video_url=video_url,
            video_platform=video_platform,
            video_external_id=video_external_id,
        )
        self.session.add(capture)
        await self.session.flush()

        logger.info("Registered new capture %s (id=%d, source=%s)", capture_uuid, capture.id, source)
        return capture, True

    async def upload_original(
        self,
        capture_id: int,
        file_bytes: bytes,
        original_filename: str,
        mime_type: str,
    ) -> Capture | None:
        """Save original file to disk and update capture record."""
        capture = await self.capture_repo.get_by_id(capture_id)
        if not capture:
            return None

        # Compute SHA256
        sha256 = hashlib.sha256(file_bytes).hexdigest()

        # Check for duplicate content
        existing = await self.capture_repo.get_by_sha256(sha256)
        if existing and existing.id != capture_id:
            logger.warning("Duplicate capture content detected: %s", sha256)
            # Still save this one but mark as duplicate
            capture.error_message = f"Duplicate of capture {existing.uuid}"

        # Determine storage path: data/captures/YYYY/MM/uuid.ext
        captured_dt = capture.captured_at
        year = captured_dt.strftime("%Y")
        month = captured_dt.strftime("%m")
        ext = Path(original_filename).suffix or ".m4a"
        if ext.lower() not in (".m4a", ".mp4", ".aac", ".mp3", ".wav", ".ogg", ".webm", ".flac", ".txt"):
            ext = ".m4a"
        rel_path = Path(year) / month / f"{capture.uuid}{ext}"
        abs_path = Path(self.settings.CAPTURE_STORAGE_DIR) / rel_path
        abs_path.parent.mkdir(parents=True, exist_ok=True)

        # Atomic write
        temp_path = abs_path.with_suffix(abs_path.suffix + ".tmp")
        with open(temp_path, "wb") as f:
            f.write(file_bytes)
        temp_path.replace(abs_path)

        # Update capture record
        capture.original_path = str(rel_path)
        capture.original_filename = original_filename
        capture.original_size = len(file_bytes)
        capture.original_sha256 = sha256
        capture.mime_type = mime_type
        capture.status = CaptureStatus.UPLOADED.value
        capture.updated_at = utcnow()

        await self.session.flush()
        logger.info("Saved original for capture %s to %s (%d bytes)", capture.uuid, rel_path, len(file_bytes))
        return capture

    async def process_capture(self, capture_id: int) -> Capture | None:
        """Run the full processing pipeline for a capture."""
        capture = await self.capture_repo.get_by_id(capture_id)
        if not capture:
            logger.error("Capture %d not found", capture_id)
            return None

        if capture.status in (CaptureStatus.COMPLETED.value, CaptureStatus.ARCHIVED.value):
            logger.info("Capture %s already processed", capture.uuid)
            return capture

        try:
            # Stage 1: Transcribe (if audio)
            if capture.source == CaptureSource.VOICE.value and capture.original_path:
                await self._run_stage(capture, "transcribe", lambda: self._transcribe(capture))

            # Stage 2: Extract structured data
            await self._run_stage(capture, "extract", lambda: self._extract(capture))

            # Stage 3: Validate confidence
            await self._run_stage(capture, "validate", lambda: self._validate(capture))

            # Stage 4: Create entities
            await self._run_stage(capture, "create", lambda: self._create_entities(capture))

            # Stage 5: Notify
            await self._run_stage(capture, "notify", lambda: self._notify(capture))

            capture.status = CaptureStatus.COMPLETED.value
            capture.processing_completed_at = utcnow()
            await self.session.flush()
            logger.info("Capture %s processed successfully", capture.uuid)

        except Exception as e:
            logger.exception("Processing failed for capture %s: %s", capture.uuid, e)
            capture.retry_count += 1
            capture.error_message = str(e)
            if capture.retry_count >= self.settings.CAPTURE_MAX_RETRIES:
                capture.status = CaptureStatus.FAILED.value
            else:
                capture.status = CaptureStatus.PENDING.value
            capture.processing_completed_at = utcnow()
            await self.session.flush()

        return capture

    async def _run_stage(
        self,
        capture: Capture,
        stage: str,
        func,
    ) -> None:
        """Run a processing stage with timing and error tracking."""
        run_number = await self.run_repo.get_next_run_number(capture.id)
        start = datetime.utcnow()
        run = await self.run_repo.create_run(capture.id, run_number, stage, "started")
        try:
            result = await func()
            duration_ms = int((datetime.utcnow() - start).total_seconds() * 1000)
            await self.run_repo.complete_run(
                run.id, "completed", output_summary=str(result)[:500] if result else None, duration_ms=duration_ms
            )
        except Exception as e:
            duration_ms = int((datetime.utcnow() - start).total_seconds() * 1000)
            await self.run_repo.complete_run(run.id, "failed", error=str(e), duration_ms=duration_ms)
            raise

    async def _transcribe(self, capture: Capture) -> str:
        """Transcribe audio file to text."""
        if not capture.original_path:
            raise ValueError("No original file to transcribe")

        abs_path = Path(self.settings.CAPTURE_STORAGE_DIR) / capture.original_path
        if not abs_path.exists():
            raise FileNotFoundError(f"Audio file not found: {abs_path}")

        text = await self.ai_provider.transcribe_audio(str(abs_path))
        if not text:
            raise RuntimeError("Transcription returned empty result")

        capture.text_content = text
        capture.status = CaptureStatus.EXTRACTING.value
        await self.session.flush()
        return text

    async def _extract(self, capture: Capture) -> list[ExtractedCard]:
        """Extract structured cards from text."""
        text = capture.text_content
        if not text:
            raise ValueError("No text content to extract from")

        context = await self._build_context(capture.user_id)
        cards = await self.ai_provider.extract_from_text(text, context)
        if not cards:
            logger.warning("No cards extracted from capture %s", capture.uuid)

        capture.status = CaptureStatus.VALIDATING.value
        await self.session.flush()
        return cards

    async def _validate(self, capture: Capture) -> dict[str, Any]:
        """Validate extracted cards against confidence threshold."""
        text = capture.text_content or ""
        context = await self._build_context(capture.user_id)
        cards = await self.ai_provider.extract_from_text(text, context)

        threshold = self.settings.CAPTURE_AUTO_CREATE_MIN_CONFIDENCE
        results = {
            "auto_create": [],
            "review": [],
            "rejected": [],
        }

        for card in cards:
            if card.confidence >= threshold:
                results["auto_create"].append(card)
            else:
                results["review"].append(card)

        if not results["auto_create"] and not results["review"]:
            raise ValueError("No valid cards extracted")

        capture.status = CaptureStatus.CREATING.value
        await self.session.flush()
        return results

    async def _create_entities(self, capture: Capture) -> dict[str, list[int]]:
        """Create Entry/Task entities from validated cards."""
        text = capture.text_content or ""
        context = await self._build_context(capture.user_id)
        cards = await self.ai_provider.extract_from_text(text, context)

        threshold = self.settings.CAPTURE_AUTO_CREATE_MIN_CONFIDENCE
        entry_ids: list[int] = []
        task_ids: list[int] = []

        for card in cards:
            if card.confidence < threshold:
                # Low confidence - create inbox entry instead
                entry = await self.entry_repo.create(
                    user_id=capture.user_id,
                    type="Note",
                    title=card.title,
                    description=card.description,
                    source="capture",
                    tags_json=["inbox", "low_confidence"],
                    confidence=card.confidence,
                    needs_ai_processing=True,
                    raw_input=capture.text_content,
                )
                await self.link_repo.create_link(capture.id, "inbox", entry.id, card.confidence)
                entry_ids.append(entry.id)
                continue

            if card.is_task:
                task = await self._create_task_from_card(capture.user_id, card)
                await self.link_repo.create_link(capture.id, "task", task.id, card.confidence)
                task_ids.append(task.id)
            else:
                entry = await self._create_entry_from_card(capture.user_id, card, capture)
                await self.link_repo.create_link(capture.id, "entry", entry.id, card.confidence)
                entry_ids.append(entry.id)

        return {"entry_ids": entry_ids, "task_ids": task_ids}

    async def _create_entry_from_card(
        self,
        user_id: int,
        card: ExtractedCard,
        capture: Capture,
    ) -> Entry:
        """Create an Entry from an ExtractedCard."""
        entry = await self.entry_repo.create(
            user_id=user_id,
            type=card.type,
            title=card.title,
            description=card.description,
            priority=card.priority,
            source=card.source or "capture",
            source_url=str(card.source_url) if card.source_url else None,
            image_url=str(card.image_url) if card.image_url else None,
            tags_json=card.tags,
            details_json=card.details,
            personal_notes=card.personal_notes,
            confidence=card.confidence,
            needs_ai_processing=card.needs_ai_processing,
            raw_input=card.raw_input or capture.text_content,
        )

        # Log action
        async with self.action_log.action_group(actor="ai") as ctx:
            ctx.log("create", "entry", entry.id, None, entry.to_dict())

        return entry

    async def _create_task_from_card(
        self,
        user_id: int,
        card: ExtractedCard,
    ) -> Task:
        """Create a Task from an ExtractedCard."""
        from app.config import get_settings
        from app.core.time import to_storage_utc

        settings = get_settings()
        due_at = card.due_at
        if due_at is not None:
            due_at = to_storage_utc(due_at, settings.TIMEZONE)

        task = await self.task_repo.create(
            user_id=user_id,
            project_id=None,
            title=card.title,
            description=card.description,
            status=TaskStatus.TODO.value,
            priority=card.priority,
            due_at=due_at,
            recurrence_rule=card.recurrence_rule,
            reminder_mode=card.reminder_mode,
        )

        # Create reminders
        if task.due_at and task.reminder_mode != "off":
            await self.tasks_service._create_task_reminders(task)

        async with self.action_log.action_group(actor="ai") as ctx:
            ctx.log("create", "task", task.id, None, task.to_dict())

        return task

    async def _notify(self, capture: Capture) -> None:
        """Send Telegram notification about processed capture."""
        from html import escape

        # Get created entity links
        links = await self.link_repo.get_links_for_capture(capture.id)
        if not links:
            return

        # Build notification message
        parts = [f"✅ <b>Захват обработан</b> <code>{capture.uuid[:8]}</code>"]
        if capture.text_content:
            snippet = " ".join(capture.text_content.split())
            if len(snippet) > 140:
                snippet = snippet[:140] + "…"
            parts.append(f"<i>{escape(snippet)}</i>")

        for link in links:
            if link.entity_type == "task":
                title = None
                try:
                    task = await self.session.get(Task, link.entity_id)
                    title = task.title if task else None
                except Exception:  # noqa: BLE001
                    title = None
                label = escape(title) if title else f"#{link.entity_id}"
                parts.append(f"📋 Задача #{link.entity_id}: <b>{label}</b> ({link.confidence:.0%})")
            elif link.entity_type == "entry":
                title = None
                try:
                    entry = await self.session.get(Entry, link.entity_id)
                    title = entry.title if entry else None
                except Exception:  # noqa: BLE001
                    title = None
                label = escape(title) if title else f"#{link.entity_id}"
                parts.append(f"📝 Карточка #{link.entity_id}: <b>{label}</b> ({link.confidence:.0%})")
            elif link.entity_type == "inbox":
                parts.append(f"📥 Входящие #{link.entity_id} — нужно уточнить")

        message = "\n".join(parts)
        logger.info("Capture notification: %s", message)

        # Actually deliver to the owner via Telegram (best-effort).
        try:
            from app.bot.loader import get_bot

            bot = get_bot()
            sent = await bot.send_message(self.settings.OWNER_TELEGRAM_ID, message)
            logger.info(
                "Telegram capture notification sent to owner (chat=%s, message_id=%s)",
                sent.chat.id,
                sent.message_id,
            )
        except Exception as exc:  # noqa: BLE001
            # Bot may not be available (CLI/tests) — never fail the pipeline on notify.
            logger.warning("Telegram notification not sent: %s", exc)

    async def _build_context(self, user_id: int) -> dict[str, Any]:
        """Build AI context from user's current state."""
        from app.db.repositories.projects import ProjectRepository
        project_repo = ProjectRepository(self.session)
        projects = await project_repo.get_active_projects(user_id)
        recent = await self.entry_repo.get_recent(user_id, days=7)
        recent_types = list({e.type for e in recent})

        local_now = to_local(utcnow(), self.settings.TIMEZONE)
        return {
            "user_id": user_id,
            "active_projects": [p.title for p in projects],
            "recent_entry_types": recent_types,
            "current_date": local_now.date().isoformat(),
            "current_datetime": local_now.isoformat(timespec="seconds"),
            "weekday": local_now.strftime("%A"),
            "timezone": self.settings.TIMEZONE,
        }

    async def retry_capture(self, capture_id: int) -> Capture | None:
        """Retry a failed capture."""
        capture = await self.capture_repo.get_by_id(capture_id)
        if not capture:
            return None
        if capture.status not in (CaptureStatus.FAILED.value, CaptureStatus.REVIEW.value):
            return capture

        capture.status = CaptureStatus.PENDING.value
        capture.error_message = None
        await self.session.flush()
        return await self.process_capture(capture_id)

    async def get_capture_status(self, capture_id: int) -> dict[str, Any] | None:
        """Get detailed capture status with processing runs."""
        capture = await self.capture_repo.get_by_id(capture_id)
        if not capture:
            return None

        runs = await self.run_repo.get_runs_for_capture(capture_id)
        links = await self.link_repo.get_links_for_capture(capture_id)

        return {
            "capture": {
                "id": capture.id,
                "uuid": capture.uuid,
                "status": capture.status,
                "source": capture.source,
                "captured_at": capture.captured_at.isoformat() if capture.captured_at else None,
                "received_at": capture.received_at.isoformat() if capture.received_at else None,
                "original_filename": capture.original_filename,
                "original_size": capture.original_size,
                "duration_seconds": capture.duration_seconds,
                "text_content": capture.text_content,
                "retry_count": capture.retry_count,
                "error_message": capture.error_message,
            },
            "runs": [
                {
                    "run_number": r.run_number,
                    "stage": r.stage,
                    "status": r.status,
                    "input_summary": r.input_summary,
                    "output_summary": r.output_summary,
                    "error": r.error,
                    "duration_ms": r.duration_ms,
                    "started_at": r.started_at.isoformat() if r.started_at else None,
                    "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                }
                for r in runs
            ],
            "links": [
                {
                    "entity_type": l.entity_type,
                    "entity_id": l.entity_id,
                    "confidence": l.confidence,
                }
                for l in links
            ],
        }


async def create_device(
    session: AsyncSession,
    user_id: int,
    name: str,
    token: str,
) -> Device:
    """Create a new registered device with token."""
    import hashlib

    from app.db.repositories.captures import DeviceRepository

    device_repo = DeviceRepository(session)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    token_prefix = token_hash[:8]

    # Check if device with this token already exists
    existing = await device_repo.get_by_token_hash(token_hash)
    if existing:
        raise ValueError("Device with this token already exists")

    device = Device(
        user_id=user_id,
        name=name,
        token_hash=token_hash,
        token_prefix=token_prefix,
    )
    session.add(device)
    await session.flush()
    return device


async def revoke_device(session: AsyncSession, device_id: int, user_id: int) -> bool:
    """Revoke a device."""
    from app.db.repositories.captures import DeviceRepository
    device_repo = DeviceRepository(session)
    device = await device_repo.get_by_id(device_id)
    if not device or device.user_id != user_id:
        return False
    await device_repo.revoke_device(device_id)
    return True


async def list_devices(session: AsyncSession, user_id: int) -> list[Device]:
    """List user's devices."""
    from app.db.repositories.captures import DeviceRepository
    device_repo = DeviceRepository(session)
    return await device_repo.get_active_devices(user_id)