"""Callback query handlers for inline keyboards."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy import select

from app.bot.keyboards.cards import (
    ENTRY_STATUS_NEXT,
    ENTRY_STATUS_TITLES,
    get_entry_keyboard,
    get_main_menu_keyboard,
    get_task_keyboard,
)
from app.bot.loader import get_session_factory
from app.config import get_settings
from app.core.time import format_datetime_local
from app.db.models import StatusOption
from app.schemas.entries import EntryUpdate
from app.schemas.tasks import TaskUpdate
from app.services.action_log import ActionLogService
from app.services.backup import BackupService
from app.services.entries import EntriesService as EntryService
from app.services.inbox import InboxService
from app.services.reminders import ReminderService
from app.services.tasks import TaskService

logger = logging.getLogger(__name__)

router = Router()


def register_callback_handlers(dp) -> None:
    dp.include_router(router)


def _settings_tz() -> str:
    return get_settings().TIMEZONE


async def _entry_status_title(session, entry) -> str:
    """Resolve an entry's status title (defaults to New when unset)."""
    if not entry.status_id:
        return "New"
    option = await session.get(StatusOption, entry.status_id)
    return option.title if option else "New"


# ─── Main Menu Callbacks ───
@router.callback_query(F.data == "menu_today")
async def cb_menu_today(callback: CallbackQuery) -> None:
    """Show today's plan via callback."""
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        task_service = TaskService(session)
        tasks = await task_service.get_today_tasks(user_id)

    if not tasks:
        await callback.message.edit_text(
            "📅 <b>На сегодня задач нет!</b> 🎉",
            reply_markup=get_main_menu_keyboard(),
        )
        await callback.answer()
        return

    tz = _settings_tz()
    text = "📅 <b>План на сегодня:</b>\n\n"
    for i, task in enumerate(tasks, 1):
        priority_emoji = {1: "🔴", 2: "🟡", 3: "🟢"}.get(task.priority, "🟡")
        due_str = format_datetime_local(task.due_at, tz) if task.due_at else "в любое время"
        text += f"{i}. {priority_emoji} <b>{task.title}</b> — {due_str}\n"

    await callback.message.edit_text(text, reply_markup=get_main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "menu_tasks")
async def cb_menu_tasks(callback: CallbackQuery) -> None:
    """Show tasks list via callback."""
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        task_service = TaskService(session)
        tasks = await task_service.list_tasks(user_id, include_completed=False, limit=20)

    if not tasks:
        await callback.message.edit_text("📋 <b>Задач нет</b>", reply_markup=get_main_menu_keyboard())
        await callback.answer()
        return

    tz = _settings_tz()
    text = "📋 <b>Задачи:</b>\n\n"
    for i, task in enumerate(tasks, 1):
        priority_emoji = {1: "🔴", 2: "🟡", 3: "🟢"}.get(task.priority, "🟡")
        due_str = format_datetime_local(task.due_at, tz) if task.due_at else "без дедлайна"
        status_emoji = {"todo": "📋", "in_progress": "🔄"}.get(task.status, "📋")
        text += f"{i}. {status_emoji} {priority_emoji} <b>{task.title}</b> — {due_str}\n"

    await callback.message.edit_text(text, reply_markup=get_main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "menu_inbox")
async def cb_menu_inbox(callback: CallbackQuery) -> None:
    """Show inbox via callback."""
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        inbox_service = InboxService(session)
        entries = await inbox_service.get_pending_ai_entries(user_id, limit=10)

    if not entries:
        await callback.message.edit_text(
            "📥 <b>Входящие пусты</b> ✅",
            reply_markup=get_main_menu_keyboard(),
        )
        await callback.answer()
        return

    text = f"📥 <b>Входящие ({len(entries)}):</b>\n\n"
    for i, entry in enumerate(entries, 1):
        text += f"{i}. <b>{entry.title}</b> ({entry.type})\n"
        if entry.description:
            text += f"   {entry.description[:100]}...\n\n"

    await callback.message.edit_text(text, reply_markup=get_main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "menu_entries")
async def cb_menu_entries(callback: CallbackQuery) -> None:
    """Show all entries via callback."""
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        entry_service = EntryService(session)
        entries = await entry_service.list_entries(user_id, limit=20)

    if not entries:
        await callback.message.edit_text("📝 <b>Записей нет</b>", reply_markup=get_main_menu_keyboard())
        await callback.answer()
        return

    text = f"📝 <b>Записи ({len(entries)}):</b>\n\n"
    for i, entry in enumerate(entries, 1):
        text += f"{i}. <b>{entry.title}</b> ({entry.type})\n"

    await callback.message.edit_text(text, reply_markup=get_main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "menu_search")
async def cb_menu_search(callback: CallbackQuery) -> None:
    """Explain how to run a search (search input is a text command)."""
    text = (
        "🔍 <b>Поиск</b>\n\n"
        "Напиши: <code>/search запрос</code>\n"
        "Например: <code>/search рецепт</code>\n\n"
        "Или просто: «найди про рецепты»."
    )
    await callback.message.edit_text(text, reply_markup=get_main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "menu_settings")
async def cb_menu_settings(callback: CallbackQuery) -> None:
    """Show settings."""
    tz = _settings_tz()
    ai_ready = bool(get_settings().ai_api_key)
    text = (
        "⚙️ <b>Настройки</b>\n\n"
        f"👤 Владелец: <code>{callback.from_user.id}</code>\n"
        f"🌍 Часовой пояс: {tz}\n"
        f"🤖 AI: {'configured' if ai_ready else 'not configured'} ({get_settings().AI_PROVIDER}, {get_settings().AI_MODEL})\n"
        f"⏰ Напоминания: включены\n\n"
        "<i>Настройки редактируются через переменные окружения.</i>"
    )
    await callback.message.edit_text(text, reply_markup=get_main_menu_keyboard())
    await callback.answer()


@router.callback_query(F.data == "menu_backup")
async def cb_menu_backup(callback: CallbackQuery) -> None:
    """Create SQLite backup and JSON export via callback."""
    await callback.message.edit_text("💾 Создаю бэкап...")
    await callback.answer()

    try:
        async with get_session_factory()() as session:
            backup_service = BackupService(session)
            sqlite_path = await backup_service.create_sqlite_backup()
            json_path = await backup_service.create_json_export(callback.from_user.id)
    except Exception as exc:
        logger.exception("Backup callback failed: %s", exc)
        await callback.message.edit_text(
            "❌ <b>Не удалось создать бэкап</b>\nПопробуй ещё раз или проверь логи сервера.",
            reply_markup=get_main_menu_keyboard(),
        )
        return

    text = (
        "✅ <b>Бэкап создан</b>\n\n"
        f"🗃 SQLite: <code>{sqlite_path.name}</code>\n"
        f"📄 JSON: <code>{json_path.name}</code>\n\n"
        "Файлы сохранены в <code>data/backups/</code>"
    )
    await callback.message.edit_text(text, reply_markup=get_main_menu_keyboard())


# ─── Entry Callbacks ───
@router.callback_query(F.data.startswith("entry_status:"))
async def cb_entry_status(callback: CallbackQuery) -> None:
    """Change entry status: entry_status:<entry_id>:<status_key|next>."""
    parts = callback.data.split(":")
    try:
        entry_id = int(parts[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

    status_key = parts[2] if len(parts) > 2 else "next"
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        entry_service = EntryService(session)
        entry = await entry_service.get_entry(entry_id, user_id)
        if not entry:
            await callback.answer("Запись не найдена", show_alert=True)
            return

        current_title = await _entry_status_title(session, entry)
        if status_key == "next":
            status_key = ENTRY_STATUS_NEXT.get(current_title, ("in_progress", ""))[0]

        new_status = ENTRY_STATUS_TITLES.get(status_key)
        if not new_status:
            await callback.answer("Неизвестный статус", show_alert=True)
            return

        stmt = select(StatusOption).where(
            StatusOption.entity_type == "entry",
            StatusOption.title == new_status,
        )
        status_opt = (await session.execute(stmt)).scalar_one_or_none()
        if not status_opt:
            await callback.answer(f"Статус «{new_status}» не найден", show_alert=True)
            return

        await entry_service.update_entry(
            user_id,
            entry_id,
            EntryUpdate(status_id=status_opt.id),
        )

    await callback.message.edit_reply_markup(
        reply_markup=get_entry_keyboard(entry_id, new_status)
    )
    await callback.answer(f"Статус: {new_status}")


@router.callback_query(F.data.startswith("entry_delete:"))
async def cb_entry_delete(callback: CallbackQuery) -> None:
    """Delete entry."""
    try:
        entry_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        entry_service = EntryService(session)
        success = await entry_service.delete_entry(entry_id, user_id)

    if success:
        await callback.message.edit_text("🗑 <b>Запись удалена</b>", reply_markup=None)
        await callback.answer("Удалено")
    else:
        await callback.answer("Не удалось удалить", show_alert=True)


@router.callback_query(F.data.startswith("entry_undo:"))
async def cb_entry_undo(callback: CallbackQuery) -> None:
    """Undo entry action."""
    try:
        entry_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

    async with get_session_factory()() as session:
        action_log = ActionLogService(session)
        success, msg, _ = await action_log.undo_last_action(entity_type="entry", entity_id=entry_id)

    await callback.answer(msg, show_alert=not success)


# ─── Task Callbacks ───
@router.callback_query(F.data.startswith("task_status:"))
async def cb_task_status(callback: CallbackQuery) -> None:
    """Change task status: task_status:<status>:<task_id>."""
    parts = callback.data.split(":")
    status = parts[1] if len(parts) > 1 else ""
    try:
        task_id = int(parts[2])
    except (IndexError, ValueError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return

    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        task_service = TaskService(session)
        task = await task_service.get_task(task_id, user_id)

        if not task:
            await callback.answer("Задача не найдена", show_alert=True)
            return

        updated = await task_service.update_task(
            task_id,
            user_id,
            TaskUpdate(status=status),
        )

        if updated:
            await callback.message.edit_reply_markup(
                reply_markup=get_task_keyboard(task.id, updated.status)
            )
            await callback.answer(f"Статус: {status}")
        else:
            await callback.answer("Ошибка обновления", show_alert=True)


@router.callback_query(F.data.startswith("task_done:"))
async def cb_task_done(callback: CallbackQuery) -> None:
    """Mark task as done."""
    try:
        task_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        task_service = TaskService(session)
        task = await task_service.complete_task(task_id, user_id)

    if task:
        await callback.message.edit_reply_markup(
            reply_markup=get_task_keyboard(task.id, task.status)
        )
        await callback.answer("✅ Задача выполнена!")
    else:
        await callback.answer("Не удалось выполнить", show_alert=True)


@router.callback_query(F.data.startswith("task_delete:"))
async def cb_task_delete(callback: CallbackQuery) -> None:
    """Delete task."""
    try:
        task_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        task_service = TaskService(session)
        success = await task_service.delete_task(task_id, user_id)

    if success:
        await callback.message.edit_text("🗑 <b>Задача удалена</b>", reply_markup=None)
        await callback.answer("Удалено")
    else:
        await callback.answer("Не удалось удалить", show_alert=True)


@router.callback_query(F.data.startswith("task_remind:"))
async def cb_task_remind(callback: CallbackQuery) -> None:
    """Create/refresh reminder for task at its due time."""
    try:
        task_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        task_service = TaskService(session)
        task = await task_service.get_task(task_id, user_id)

        if not task or not task.due_at:
            await callback.answer("У задачи нет дедлайна", show_alert=True)
            return

        reminder_service = ReminderService(session)
        tz = _settings_tz()
        await reminder_service.create_reminder(
            user_id=user_id,
            entity_type="task",
            entity_id=task.id,
            message_text=f"{task.title}\nДедлайн: {format_datetime_local(task.due_at, tz)}",
            scheduled_at=task.due_at,
        )

    await callback.answer("⏰ Напоминание установлено!")


@router.callback_query(F.data.startswith("task_undo:"))
async def cb_task_undo(callback: CallbackQuery) -> None:
    """Undo last task action (e.g. completed -> previous status)."""
    try:
        task_id = int(callback.data.split(":")[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректная кнопка", show_alert=True)
        return
    user_id = callback.from_user.id

    async with get_session_factory()() as session:
        action_log = ActionLogService(session)
        success, msg, _ = await action_log.undo_last_action(entity_type="task", entity_id=task_id)
        task = None
        if success:
            task = await TaskService(session).get_task(task_id, user_id)

    if task is not None:
        await callback.message.edit_reply_markup(
            reply_markup=get_task_keyboard(task.id, task.status)
        )

    await callback.answer(msg, show_alert=not success)


# ─── Generic Callbacks ───
@router.callback_query(F.data == "cancel")
async def cb_cancel(callback: CallbackQuery) -> None:
    """Cancel action."""
    await callback.message.edit_text("❌ Отменено", reply_markup=None)
    await callback.answer()


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    """No-op for pagination display."""
    await callback.answer()
