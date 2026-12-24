"""Inbox Service - Central pipeline for processing all user inputs."""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.router import IntentRouter, clarification_manager
from app.core.time import utcnow
from app.db.models import Entry, EntryType, Task, TaskStatus
from app.db.repositories.actions import ActionRepository
from app.db.repositories.assets import AssetRepository
from app.db.repositories.entries import EntryRepository
from app.db.repositories.tasks import TaskRepository
from app.schemas.ai import ExtractedCard, IntentResult
from app.services.action_log import ActionLogService

logger = logging.getLogger(__name__)


class InboxService:
    """Central inbox processor: text, URLs, photos, voice → structured data."""

    def __init__(self, session: AsyncSession):
        self.session = session
        self.entry_repo = EntryRepository(session)
        self.task_repo = TaskRepository(session)
        self.asset_repo = AssetRepository(session)
        self.action_repo = ActionRepository(session)
        self.action_log = ActionLogService(session)
        self.router = IntentRouter()

    async def process_text(
        self,
        user_id: int,
        text: str | None = None,
        raw_text: str | None = None,
        telegram_message_id: int | None = None,
    ) -> IntentResult:
        """Process free text message through AI classification."""
        # Support both 'text' and 'raw_text' parameter names
        input_text = text or raw_text or ""
        context = await self._build_context(user_id)
        result = await self.router.classify(input_text, context)
        intent = result.intent.value if hasattr(result.intent, "value") else str(result.intent)

        # Chat with the assistant
        if intent == "chat":
            reply = await self.router.chat(input_text)
            if reply:
                result.response_text = reply
            return result

        # Create tasks/entries from the free text via structured extraction
        if not result.needs_clarification and intent in ("create_task", "create_entry"):
            cards = await self.router.extract(input_text, context)
            entry_ids: list[int] = []
            task_ids: list[int] = []
            for card in cards:
                if intent == "create_task" and not card.is_task:
                    card.is_task = True

            # Deterministically compute relative deadlines ("через 2 минуты", "через час")
            # from the exact message time instead of trusting the model's arithmetic.
            if len(cards) == 1 and cards[0].is_task:
                from app.config import get_settings
                from app.core.time import parse_relative_due

                relative_due = parse_relative_due(input_text, tz_name=get_settings().TIMEZONE)
                if relative_due is not None:
                    cards[0].due_at = relative_due

            for card in cards:
                created = await self._create_entry_from_card(user_id, card)
                if isinstance(created, Task):
                    task_ids.append(created.id)
                else:
                    entry_ids.append(created.id)
            if task_ids:
                result.entities = {**result.entities, "task_id": task_ids[0]}
                result.needs_clarification = False
            elif entry_ids:
                result.entities = {**result.entities, "entry_id": entry_ids[0]}
                result.needs_clarification = False

        # If clarification needed, store for next message
        if result.needs_clarification:
            clarification_manager.set_pending(user_id, {
                "original_text": input_text,
                "partial_result": result.model_dump(),
                "telegram_message_id": telegram_message_id,
            })

        return result

    async def process_clarification(
        self,
        user_id: int,
        answer: str,
    ) -> IntentResult:
        """Process user's answer to clarification question."""
        pending = clarification_manager.get_pending(user_id)
        if not pending:
            # No pending clarification, treat as new input
            return await self.process_text(user_id, answer)

        # TODO: Implement multi-turn clarification with AI
        # For now, treat as new input with context
        original = pending["original_text"]
        combined = f"{original}\n\nУточнение пользователя: {answer}"
        return await self.process_text(user_id, combined)

    async def process_url(
        self,
        user_id: int,
        url: str,
        telegram_message_id: int | None = None,
    ) -> IntentResult:
        """Process a URL - fetch and extract card."""
        # Register as temporary asset
        asset = await self.asset_repo.create_asset(
            user_id=user_id,
            telegram_file_id=f"url:{url}",
            local_path=url,
            media_type="document",
            ttl_hours=1,
        )

        # Extract content and create card
        card = await self.router.extract_from_url(url)
        if card:
            entry = await self._create_entry_from_card(user_id, card, asset_id=asset.id)
            return IntentResult(
                intent="create_entry",
                confidence=card.confidence,
                entities={"entry_id": entry.id},
                raw_text=url,
            )

        return IntentResult(
            intent="create_entry",
            confidence=0.0,
            entities={},
            raw_text=url,
            clarification_questions=["Не удалось извлечь данные из ссылки. Опишите, что это вручную?"],
        )

    async def process_photo(
        self,
        user_id: int,
        telegram_file_id: str,
        local_path: str,
        caption: str | None = None,
        telegram_message_id: int | None = None,
    ) -> IntentResult:
        """Process a photo through vision model."""
        asset = await self.asset_repo.create_asset(
            user_id=user_id,
            telegram_file_id=telegram_file_id,
            local_path=local_path,
            media_type="photo",
        )

        # Try AI vision extraction
        card = await self.router.extract_from_image(f"file://{local_path}")
        if card:
            entry = await self._create_entry_from_card(user_id, card, asset_id=asset.id)
            await self.asset_repo.mark_processed(asset.id)
            return IntentResult(
                intent="create_entry",
                confidence=card.confidence,
                entities={"entry_id": entry.id},
                raw_text=caption or "[фото]",
            )

        # Fallback: save as entry with photo reference
        entry = await self.entry_repo.create(
            user_id=user_id,
            type=EntryType.NOTE.value,
            title=caption or "Фото",
            description=caption,
            source="telegram",
            image_url=f"file://{local_path}",
            tags_json=["photo"],
            needs_ai_processing=True,
            raw_input=caption or "[фото без подписи]",
        )

        return IntentResult(
            intent="create_entry",
            confidence=0.5,
            entities={"entry_id": entry.id},
            raw_text=caption or "[фото]",
            needs_clarification=True,
            clarification_questions=["Что на фото? Это товар, место, чек, заметка или что-то другое?"],
        )

    async def process_voice(
        self,
        user_id: int,
        telegram_file_id: str,
        local_path: str,
        telegram_message_id: int | None = None,
    ) -> IntentResult:
        """Process voice message - transcribe and process as text."""
        asset = await self.asset_repo.create_asset(
            user_id=user_id,
            telegram_file_id=telegram_file_id,
            local_path=local_path,
            media_type="voice",
        )

        # Transcribe
        text = await self.router.transcribe_audio(local_path)
        if not text:
            return IntentResult(
                intent="create_entry",
                confidence=0.0,
                entities={},
                raw_text="[голосовое сообщение]",
                clarification_questions=["Не удалось распознать речь. Попробуйте еще раз или напишите текстом."],
            )

        # Process transcribed text
        result = await self.process_text(user_id, text, telegram_message_id)
        await self.asset_repo.mark_processed(asset.id)
        return result

    async def _create_entry_from_card(
        self,
        user_id: int,
        card: ExtractedCard,
        asset_id: int | None = None,
    ) -> Entry:
        """Create database entry from extracted card."""
        # Determine if it's a task
        if card.is_task:
            return await self._create_task_from_card(user_id, card)

        # Create entry
        entry = await self.entry_repo.create(
            user_id=user_id,
            type=card.type,
            title=card.title,
            description=card.description,
            priority=card.priority,
            source=card.source or "telegram",
            source_url=str(card.source_url) if card.source_url else None,
            image_url=str(card.image_url) if card.image_url else None,
            tags_json=card.tags,
            details_json=card.details,
            personal_notes=card.personal_notes,
            confidence=card.confidence,
            needs_ai_processing=card.needs_ai_processing,
            raw_input=card.raw_input,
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
        """Create task from card with task fields."""
        from app.config import get_settings
        from app.core.time import to_storage_utc
        from app.services.tasks import TaskService

        # Find or create project if mentioned
        project_id = None
        if card.details.get("project"):
            # TODO: Look up or create project
            pass

        due_at = card.due_at
        if due_at is not None:
            due_at = to_storage_utc(due_at, get_settings().TIMEZONE)

        task = await self.task_repo.create(
            user_id=user_id,
            project_id=project_id,
            title=card.title,
            description=card.description,
            status=TaskStatus.TODO.value,
            priority=card.priority,
            due_at=due_at,
            recurrence_rule=card.recurrence_rule,
            reminder_mode=card.reminder_mode,
        )

        # Create reminders at due time (and 1h before when far enough in the future)
        if task.due_at and task.reminder_mode != "off":
            await TaskService(self.session)._create_task_reminders(task)

        async with self.action_log.action_group(actor="ai") as ctx:
            ctx.log("create", "task", task.id, None, task.to_dict())

        return task

    async def save_unprocessed_text(
        self,
        user_id: int,
        text: str,
        telegram_message_id: int | None = None,
    ) -> Entry:
        """Persist a message that could not be structured (AI off or unclear) as an inbox note."""
        entry = await self.entry_repo.create(
            user_id=user_id,
            type=EntryType.NOTE.value,
            title=(text[:100].strip() or "Заметка"),
            description=text,
            source="telegram",
            tags_json=["inbox"],
            needs_ai_processing=True,
            raw_input=text,
        )
        async with self.action_log.action_group(actor="user") as ctx:
            ctx.log("create", "entry", entry.id, None, entry.to_dict())
        return entry

    async def _build_context(self, user_id: int) -> dict[str, Any]:
        """Build context for AI from user's current state."""
        # Get active projects
        from app.db.repositories.projects import ProjectRepository
        project_repo = ProjectRepository(self.session)
        projects = await project_repo.get_active_projects(user_id)

        # Get recent entry types
        recent = await self.entry_repo.get_recent(user_id, days=7)
        recent_types = list({e.type for e in recent})

        from app.config import get_settings
        from app.core.time import to_local

        settings = get_settings()
        local_now = to_local(utcnow(), settings.TIMEZONE)

        return {
            "user_id": user_id,
            "active_projects": [p.title for p in projects],
            "recent_entry_types": recent_types,
            "current_date": local_now.date().isoformat(),
            "current_datetime": local_now.isoformat(timespec="seconds"),
            "weekday": local_now.strftime("%A"),
            "timezone": settings.TIMEZONE,
        }

    async def get_pending_ai_entries(
        self,
        user_id: int,
        limit: int = 50,
    ) -> list[Entry]:
        """Get entries that need AI processing."""
        return await self.entry_repo.get_pending_ai_entries(user_id, limit)