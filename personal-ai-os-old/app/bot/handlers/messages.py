"""Message handlers for text, photos, voice, URLs, forwards."""
from __future__ import annotations

import html
import logging
import uuid

from aiogram import F, Router
from aiogram.types import Message

from app.ai.router import clarification_manager
from app.bot.keyboards.cards import get_entry_keyboard, get_task_keyboard
from app.bot.loader import get_bot
from app.core.time import utcnow
from app.db.engine import get_session_factory
from app.db.models import CaptureSource, CaptureStatus
from app.db.repositories.captures import CaptureEntityLinkRepository
from app.services.capture_processing import CaptureProcessingService
from app.services.entries import EntriesService as EntryService
from app.services.inbox import InboxService
from app.services.tasks import TaskService
from app.services.video_extraction import _extract_platform_video_id, detect_video_url

logger = logging.getLogger(__name__)

router = Router()


def register_message_handlers(dp) -> None:
    dp.include_router(router)


# ─── Text messages ───
@router.message(F.text)
async def handle_text(message: Message) -> None:
    """Handle free text messages."""
    user_id = message.from_user.id
    text = message.text.strip()

    if not text:
        return

    factory = get_session_factory()
    async with factory() as session:
        inbox_service = InboxService(session)

        # Check if user has pending clarification
        if clarification_manager.has_pending(user_id):
            result = await inbox_service.process_clarification(user_id, text)
        else:
            result = await inbox_service.process_text(
                user_id,
                text,
                telegram_message_id=message.message_id,
            )

        # Deterministic intents work without AI by delegating to command handlers
        if await _handle_text_intent(message, result):
            return

        # If the message was understood but not saved, keep it in the inbox (no data loss)
        intent = _intent_value(result.intent)
        entities = result.entities or {}
        if intent in ("create_entry", "create_task", "unknown") and not (
            entities.get("entry_id") or entities.get("task_id")
        ):
            await inbox_service.save_unprocessed_text(user_id, text, telegram_message_id=message.message_id)

        await _send_intent_result(message, result, session)


def _intent_value(intent) -> str:
    return intent.value if hasattr(intent, "value") else str(intent)


async def _handle_text_intent(message: Message, result) -> bool:
    """Route deterministic intents to existing command implementations."""
    from app.bot.handlers import commands as cmd

    intent = _intent_value(result.intent)
    if intent == "undo":
        await cmd.cmd_undo(message)
        return True
    if intent == "today":
        await cmd.cmd_today(message)
        return True
    if intent == "inbox":
        await cmd.cmd_inbox(message)
        return True
    if intent == "list_tasks":
        await cmd.cmd_tasks(message)
        return True
    if intent == "backup":
        await cmd.cmd_backup(message)
        return True
    if intent == "help":
        await cmd.cmd_help(message)
        return True
    if intent == "search":
        query = str((result.entities or {}).get("query") or message.text or "").strip()
        lower = query.lower()
        for prefix in ("найди про", "найди", "поиск", "search", "что про", "про", "где"):
            if lower.startswith(prefix):
                query = query[len(prefix):].strip(" :")
                break
        query = query or (message.text or "").strip()
        # Reuse /search by temporarily replacing the message text is not possible (immutable),
        # so search directly here.
        from app.services.entries import EntriesService as EntryService

        async with get_session_factory()() as session:
            entries = await EntryService(session).search_entries(message.from_user.id, query, limit=20)
        if not entries:
            await message.reply(f"🔍 Ничего не найдено по запросу: <code>{query}</code>")
            return True
        lines = [f"🔍 <b>Результаты поиска: {query}</b> ({len(entries)})\n"]
        for i, e in enumerate(entries, 1):
            lines.append(f"{i}. 📝 <b>{e.title}</b> ({e.type})")
            if e.description:
                lines.append(f"   {e.description[:150]}...")
        await message.reply("\n".join(lines))
        return True
    return False


# ─── URLs ───
@router.message(F.entities.as_("entities"))
async def handle_entities(message: Message, entities: list) -> None:
    """Handle messages with URLs.

    Video links (TikTok, YouTube, ...) go to the dedicated video pipeline
    (CaptureProcessingService, source="video"); everything else keeps using
    InboxService.process_url as before.
    """
    user_id = message.from_user.id

    for entity in entities:
        if entity.type in ("url", "text_link"):
            url = entity.url or message.text[entity.offset:entity.offset + entity.length]

            detected = detect_video_url(url)
            if detected is not None:
                video_url, platform = detected
                factory = get_session_factory()
                async with factory() as session:
                    capture_service = CaptureProcessingService(session)
                    capture, is_new = await capture_service.register_capture(
                        user_id=user_id,
                        capture_uuid=str(uuid.uuid4()),
                        source=CaptureSource.VIDEO.value,
                        captured_at=utcnow(),
                        text_content=None,
                        video_url=video_url,
                        video_platform=platform,
                        video_external_id=_extract_platform_video_id(video_url, platform),
                    )

                    if is_new:
                        await session.commit()
                        await message.reply(
                            "🎬 Видео принято, обрабатываю…\n" + html.escape(video_url)
                        )
                    else:
                        status = capture.status
                        if status == CaptureStatus.COMPLETED.value:
                            # Карточка уже есть — не перезапускаем обработку.
                            entry_id = None
                            try:
                                link_repo = CaptureEntityLinkRepository(session)
                                links = await link_repo.get_links_for_capture(capture.id)
                                for link in links or []:
                                    if link.entity_type == "entry":
                                        entry_id = link.entity_id
                                        break
                            except Exception:  # noqa: BLE001
                                entry_id = None
                            if entry_id:
                                await message.reply(
                                    f"🔁 Это видео уже есть в карточке #{entry_id}"
                                )
                            else:
                                await message.reply(
                                    f"🔁 Это видео уже обработано (захват #{capture.id})"
                                )
                        else:
                            # Любой не-completed статус (pending, video_*,
                            # video_retrying, failed, video_unavailable,
                            # video_rejected) = перезапуск обработки.
                            capture.status = CaptureStatus.PENDING.value
                            capture.retry_count = 0
                            capture.error_message = None
                            capture.processing_started_at = None
                            capture.processing_completed_at = None
                            await session.commit()
                            await message.reply(
                                "🎬 Видео принято, обрабатываю…\n"
                                + html.escape(video_url)
                            )
                        break  # Process first URL only

            else:
                factory = get_session_factory()
                async with factory() as session:
                    inbox_service = InboxService(session)
                    result = await inbox_service.process_url(
                        user_id,
                        url,
                        telegram_message_id=message.message_id,
                    )
                    await _send_intent_result(message, result, session)
                break  # Process first URL only


# ─── Photos ───
@router.message(F.photo)
async def handle_photo(message: Message) -> None:
    """Handle photo messages."""
    user_id = message.from_user.id
    photo = message.photo[-1]  # Largest size
    caption = message.caption or ""

    # Download photo
    bot = get_bot()
    file = await bot.get_file(photo.file_id)

    from pathlib import Path
    download_dir = Path("data/tmp")
    download_dir.mkdir(parents=True, exist_ok=True)

    local_path = download_dir / f"{photo.file_unique_id}.jpg"
    await bot.download_file(file.file_path, local_path)

    factory = get_session_factory()
    async with factory() as session:
        inbox_service = InboxService(session)
        result = await inbox_service.process_photo(
            user_id=user_id,
            telegram_file_id=photo.file_id,
            local_path=str(local_path),
            caption=caption,
            telegram_message_id=message.message_id,
        )
        await _send_intent_result(message, result, session)


# ─── Voice messages ───
@router.message(F.voice)
async def handle_voice(message: Message) -> None:
    """Handle voice messages."""
    user_id = message.from_user.id
    voice = message.voice

    # Download voice
    bot = get_bot()
    file = await bot.get_file(voice.file_id)

    from pathlib import Path
    download_dir = Path("data/tmp")
    download_dir.mkdir(parents=True, exist_ok=True)

    local_path = download_dir / f"{voice.file_unique_id}.ogg"
    await bot.download_file(file.file_path, local_path)

    factory = get_session_factory()
    async with factory() as session:
        inbox_service = InboxService(session)
        result = await inbox_service.process_voice(
            user_id=user_id,
            telegram_file_id=voice.file_id,
            local_path=str(local_path),
            telegram_message_id=message.message_id,
        )
        await _send_intent_result(message, result, session)


# ─── Documents (files) ───
@router.message(F.document)
async def handle_document(message: Message) -> None:
    """Handle document files."""
    user_id = message.from_user.id
    doc = message.document

    # Only process text-like documents
    if doc.mime_type not in ("text/plain", "text/markdown", "application/json"):
        await message.reply("📄 Этот тип файла пока не поддерживается. Пришли текст, фото, голос или ссылку.")
        return

    # Download
    bot = get_bot()
    file = await bot.get_file(doc.file_id)

    from pathlib import Path
    download_dir = Path("data/tmp")
    download_dir.mkdir(parents=True, exist_ok=True)

    local_path = download_dir / doc.file_name
    await bot.download_file(file.file_path, local_path)

    # Read content
    try:
        content = local_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        await message.reply("❌ Не удалось прочитать файл (неверная кодировка).")
        return

    # Process as text
    factory = get_session_factory()
    async with factory() as session:
        inbox_service = InboxService(session)
        result = await inbox_service.process_text(
            user_id,
            f"[Файл: {doc.file_name}]\n\n{content}",
            telegram_message_id=message.message_id,
        )
        await _send_intent_result(message, result, session)


# ─── Forwarded messages ───
@router.message(F.forward_from | F.forward_from_chat)
async def handle_forward(message: Message) -> None:
    """Handle forwarded messages."""
    user_id = message.from_user.id
    text = message.text or message.caption or "[пересланное сообщение]"

    factory = get_session_factory()
    async with factory() as session:
        inbox_service = InboxService(session)
        result = await inbox_service.process_text(
            user_id,
            f"[Переслано]\n\n{text}",
            telegram_message_id=message.message_id,
        )
        await _send_intent_result(message, result, session)


async def _send_intent_result(message: Message, result, session) -> None:
    """Send formatted response based on intent result."""
    from app.schemas.ai import IntentResult

    if not isinstance(result, IntentResult):
        return

    if result.intent == "create_entry" and result.entities.get("entry_id"):
        # Show created entry with keyboard
        entry_id = result.entities["entry_id"]
        entry_service = EntryService(session)
        entry = await entry_service.get_entry(entry_id, message.from_user.id)
        if entry:
            from app.db.models import StatusOption

            status_title = "New"
            if entry.status_id:
                status_opt = await session.get(StatusOption, entry.status_id)
                if status_opt:
                    status_title = status_opt.title
            await message.reply(
                f"✅ <b>Сохранено:</b> {entry.title}\n"
                f"📝 Тип: {entry.type}\n"
                f"🔖 Приоритет: {entry.priority}/3",
                reply_markup=get_entry_keyboard(entry.id, status_title),
            )
        return

    if result.intent == "create_task" and result.entities.get("task_id"):
        # Show created task
        task_id = result.entities["task_id"]
        task_service = TaskService(session)
        task = await task_service.get_task(task_id, message.from_user.id)
        if task:
            from app.config import get_settings
            from app.core.time import format_local

            tz = get_settings().TIMEZONE
            due_text = format_local(task.due_at, tz) if task.due_at else "без дедлайна"
            await message.reply(
                f"✅ <b>Задача создана:</b> {task.title}\n"
                f"⏰ Дедлайн: {due_text}\n"
                f"🔴 Приоритет: {task.priority}/3",
                reply_markup=get_task_keyboard(task.id, task.status),
            )
        return

    # For clarification requests
    if result.needs_clarification and result.clarification_questions:
        await message.reply(
            "❓ <b>Уточните, пожалуйста:</b>\n\n" + "\n".join(f"• {q}" for q in result.clarification_questions),
        )
        return

    # For direct responses
    response_text = getattr(result, "response_text", None)
    if response_text:
        await message.reply(response_text)
        return

    if result.needs_clarification and result.clarification_questions:
        await message.reply(
            "❓ <b>Уточните, пожалуйста:</b>\n\n"
            + "\n".join(f"• {q}" for q in result.clarification_questions)
            + "\n\n💾 Сообщение сохранено во <b>/inbox</b>, чтобы ничего не потерялось."
        )
        return

    # Default: show intent
    await message.reply(
        f"🤖 Понял как: <b>{_intent_value(result.intent)}</b> (уверенность: {result.confidence:.0%})\n"
        f"{result.raw_text[:100]}..."
    )