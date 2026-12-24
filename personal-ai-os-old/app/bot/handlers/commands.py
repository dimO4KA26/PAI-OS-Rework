"""Command handlers for the bot."""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from aiogram import Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot.keyboards.cards import get_main_menu_keyboard
from app.bot.loader import get_session_factory
from app.core.time import format_datetime_local

# Device registration
from app.db.models import Device, DeviceType
from app.services.action_log import ActionLogService
from app.services.backup import BackupService
from app.services.capture_processing import CaptureProcessingService
from app.services.entries import EntriesService as EntryService
from app.services.inbox import InboxService
from app.services.reminders import ReminderService
from app.services.screen_time import ScreenTimeService
from app.services.tasks import TaskService

logger = logging.getLogger(__name__)

router = Router()


# ─── /start ───
@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    """Welcome message and main menu."""
    await state.clear()
    text = (
        "👋 <b>Персональный AI-ассистент запущен</b>\n\n"
        "Я помогу тебе управлять:\n"
        "📋 <b>Задачи</b> — с дедлайнами, приоритетами и напоминаниями\n"
        "📝 <b>Карточки</b> — идеи, фильмы, товары, места, рецепты, цели\n"
        "🧠 <b>Память</b> — факты, предпочтения, решения\n"
        "⏰ <b>Напоминания</b> — работают даже без AI\n"
        "↩️ <b>Отмена действий</b> — «отмени последнее изменение»\n\n"
        "Просто пиши мне текстом, голосом, ссылками или фото — я всё разберу и сохраню."
    )
    await message.answer(text, reply_markup=get_main_menu_keyboard())


# ─── /help ───
@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """Show help message."""
    text = (
        "❓ <b>Помощь</b>\n\n"
        "<b>Команды:</b>\n"
        "/start — главное меню\n"
        "/today — план на сегодня\n"
        "/tasks — список задач\n"
        "/inbox — входящие (необработанные)\n"
        "/search <запрос> — поиск\n"
        "/undo — отменить последнее действие\n"
        "/backup — создать бэкап\n"
        "/help — эта справка\n\n"
        "<b>Что я понимаю:</b>\n"
        "• «Купить молоко завтра в 10» — задача с дедлайном\n"
        "• «Фильм Интерстеллар, 2014, sci-fi, 9/10» — карточка фильма\n"
        "• «Рецепт борща: свекла, капуста, мясо...» — рецепт\n"
        "• Ссылка на товар/статью/видео — автоизвлечение\n"
        "• Фото чека/товара/места — распознавание\n"
        "• Голосовое сообщение — транскрипция\n\n"
        "<b>Специальные фразы:</b>\n"
        "• «отмени» / «undo» — откат последнего действия\n"
        "• «покажи задачи на сегодня» — /today\n"
        "• «найди про рецепты» — поиск"
    )
    await message.answer(text)


# ─── /today ───
@router.message(Command("today"))
async def cmd_today(message: Message) -> None:
    """Show today's tasks."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        task_service = TaskService(session)
        EntryService(session)
        reminder_service = ReminderService(session)

        tasks = await task_service.get_today_tasks(user_id)
        overdue = await task_service.get_overdue_tasks(user_id)
        reminders = await reminder_service.get_user_reminders(user_id, status="pending")

    if not tasks and not overdue and not reminders:
        await message.answer("📅 <b>На сегодня запланирований нет</b>\n\nОтдыхай! 😌")
        return

    parts = ["📅 <b>План на сегодня</b>\n"]

    if overdue:
        parts.append("⚠️ <b>Просрочено:</b>")
        for t in overdue[:5]:
            due = format_datetime_local(t.due_at, "Europe/Chisinau") if t.due_at else "?"
            parts.append(f"  • {t.title} (дедлайн: {due})")
        parts.append("")

    if tasks:
        parts.append("✅ <b>На сегодня:</b>")
        for t in tasks[:10]:
            due = format_datetime_local(t.due_at, "Europe/Chisinau") if t.due_at else "в любое время"
            priority_emoji = {1: "🔴", 2: "🟡", 3: "🟢"}.get(t.priority, "🟡")
            parts.append(f"  {priority_emoji} {t.title} — {due}")
        parts.append("")

    if reminders:
        parts.append("⏰ <b>Напоминания:</b>")
        for r in reminders[:5]:
            when = format_datetime_local(r.scheduled_at, "Europe/Chisinau")
            parts.append(f"  • {r.message_text[:50]}... — {when}")

    await message.answer("\n".join(parts))


# ─── /tasks ───
@router.message(Command("tasks"))
async def cmd_tasks(message: Message) -> None:
    """List tasks with filters."""
    user_id = message.from_user.id

    # Parse args: /tasks [status] [project]
    args = message.text.split()[1:] if message.text else []
    status = args[0] if args else None

    async with get_session_factory()() as session:
        task_service = TaskService(session)
        tasks = await task_service.list_tasks(user_id, status=status, include_completed=False, limit=20)
        total = await task_service.count_tasks(user_id, status=status)

    if not tasks:
        await message.answer("📋 <b>Задач не найдено</b>")
        return

    text = f"📋 <b>Задачи{f' ({status})' if status else ''}</b> ({total} всего)\n\n"
    for i, t in enumerate(tasks, 1):
        due = format_datetime_local(t.due_at, "Europe/Chisinau") if t.due_at else "без дедлайна"
        priority = {1: "🔴", 2: "🟡", 3: "🟢"}.get(t.priority, "🟡")
        status_emoji = {"todo": "📋", "in_progress": "🔄", "done": "✅", "cancelled": "❌", "blocked": "🚫"}.get(t.status, "📋")
        project = f" 📁 {t.project.title}" if t.project else ""
        text += f"{i}. {status_emoji} {priority} <b>{t.title}</b>{project}\n   ⏱ {due}\n"

    await message.answer(text)


# ─── /inbox ───
@router.message(Command("inbox"))
async def cmd_inbox(message: Message) -> None:
    """Show unprocessed entries."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        inbox_service = InboxService(session)
        entries = await inbox_service.get_pending_ai_entries(user_id, limit=20)

    if not entries:
        await message.answer("📥 <b>Входящие пусты</b>\n\nВсе сообщения обработаны! ✨")
        return

    text = f"📥 <b>Входящие ({len(entries)})</b>\n\n"
    for i, e in enumerate(entries, 1):
        text += f"{i}. 📝 <b>{e.title}</b> ({e.type})\n"
        if e.description:
            text += f"   {e.description[:100]}...\n"
        text += f"   💬 <i>{e.raw_input[:80]}...</i>\n\n"

    await message.answer(text)


# ─── /search ───
@router.message(Command("search"))
async def cmd_search(message: Message) -> None:
    """Full-text search."""
    user_id = message.from_user.id
    query = message.text.split(maxsplit=1)[1] if message.text and len(message.text.split()) > 1 else ""

    if not query:
        await message.answer("🔍 Использование: <code>/search &lt;запрос&gt;</code>")
        return

    async with get_session_factory()() as session:
        entry_service = EntryService(session)
        entries = await entry_service.search_entries(user_id, query, limit=20)

    if not entries:
        await message.answer(f"🔍 Ничего не найдено по запросу: <code>{query}</code>")
        return

    text = f"🔍 <b>Результаты поиска: {query}</b> ({len(entries)})\n\n"
    for i, e in enumerate(entries, 1):
        text += f"{i}. 📝 <b>{e.title}</b> ({e.type})\n"
        if e.description:
            text += f"   {e.description[:150]}...\n\n"

    await message.answer(text)


# ─── /undo ───
@router.message(Command("undo"))
async def cmd_undo(message: Message) -> None:
    """Undo last action."""

    async with get_session_factory()() as session:
        action_log = ActionLogService(session)
        success, msg, _ = await action_log.undo_last_action()

    if success:
        await message.answer(f"↩️ <b>Отменено:</b> {msg}")
    else:
        await message.answer(f"↩️ {msg}")


# ─── /backup ───
@router.message(Command("backup"))
async def cmd_backup(message: Message) -> None:
    """Create database backup."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        backup_service = BackupService(session)

        await message.answer("💾 Создаю бэкап...")
        sqlite_path = await backup_service.create_sqlite_backup()
        json_path = await backup_service.create_json_export(user_id)

    text = (
        f"✅ <b>Бэкап создан</b>\n\n"
        f"🗃 SQLite: <code>{sqlite_path.name}</code>\n"
        f"📄 JSON: <code>{json_path.name}</code>\n\n"
        f"Файлы сохранены в <code>data/backups/</code>"
    )
    await message.answer(text)


# ─── /captures ───
@router.message(Command("captures"))
async def cmd_captures(message: Message) -> None:
    """List recent captures."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        capture_service = CaptureProcessingService(session)
        capture_repo = capture_service.capture_repo

        captures = await capture_repo.get_all(
            user_id=user_id,
            limit=20,
            order_by="captured_at",
            descending=True,
        )
        pending_count = await capture_repo.count_pending(user_id)

    if not captures:
        await message.answer("📥 <b>Захватов нет</b>\n\nИспользуй Action Button на iPhone для быстрой записи.")
        return

    text = f"📥 <b>Захваты</b> (в очереди: {pending_count})\n\n"
    for i, c in enumerate(captures, 1):
        status_emoji = {
            "pending": "⏳",
            "uploaded": "📤",
            "transcribing": "🎙",
            "extracting": "🧠",
            "validating": "✓",
            "creating": "⚙️",
            "completed": "✅",
            "failed": "❌",
            "review": "👀",
            "archived": "📦",
        }.get(c.status, "❓")

        source_emoji = "🎙" if c.source == "voice" else "📝"
        captured = format_datetime_local(c.captured_at, "Europe/Chisinau") if c.captured_at else "?"
        text += f"{i}. {status_emoji} {source_emoji} <code>{c.uuid[:8]}</code> — {captured}\n"
        if c.original_filename:
            text += f"   📎 {c.original_filename}"
            if c.original_size:
                text += f" ({c.original_size // 1024} KB)"
            text += "\n"
        if c.text_content:
            text += f"   💬 {c.text_content[:80]}...\n"
        if c.error_message:
            text += f"   ⚠️ {c.error_message[:100]}\n"
        text += "\n"

    await message.answer(text)


# ─── /capture <uuid> ───
@router.message(Command("capture"))
async def cmd_capture_detail(message: Message) -> None:
    """Show capture details and processing log."""
    user_id = message.from_user.id
    args = message.text.split()[1:] if message.text else []

    if not args:
        await message.answer("🔍 Использование: <code>/capture &lt;uuid&gt;</code>")
        return

    uuid = args[0]

    async with get_session_factory()() as session:
        capture_service = CaptureProcessingService(session)
        capture_repo = capture_service.capture_repo

        capture = await capture_repo.get_by_uuid(uuid)
        if not capture:
            await message.answer(f"❌ Захват <code>{uuid}</code> не найден")
            return
        if capture.user_id != user_id:
            await message.answer("❌ Нет доступа к этому захвату")
            return

        status = await capture_service.get_capture_status(capture.id)

    if not status:
        await message.answer("❌ Ошибка получения статуса")
        return

    c = status["capture"]
    runs = status["runs"]
    links = status["links"]

    status_emoji = {
        "pending": "⏳",
        "uploaded": "📤",
        "transcribing": "🎙",
        "extracting": "🧠",
        "validating": "✓",
        "creating": "⚙️",
        "completed": "✅",
        "failed": "❌",
        "review": "👀",
        "archived": "📦",
    }.get(c["status"], "❓")

    source_emoji = "🎙" if c["source"] == "voice" else "📝"
    captured = format_datetime_local(datetime.fromisoformat(c["captured_at"]), "Europe/Chisinau") if c["captured_at"] else "?"
    received = format_datetime_local(datetime.fromisoformat(c["received_at"]), "Europe/Chisinau") if c["received_at"] else "?"

    text = (
        f"{status_emoji} <b>Захват {source_emoji}</b>\n\n"
        f"🆔 UUID: <code>{c['uuid']}</code>\n"
        f"📊 Статус: <b>{c['status']}</b>\n"
        f"📤 Источник: {c['source']}\n"
        f"🕐 Захвачен: {captured}\n"
        f"📥 Получен: {received}\n"
    )
    if c["original_filename"]:
        text += f"📎 Файл: {c['original_filename']}\n"
        if c["original_size"]:
            text += f"📦 Размер: {c['original_size'] // 1024} KB\n"
    if c["duration_seconds"]:
        text += f"⏱ Длительность: {c['duration_seconds']:.1f} сек\n"
    if c["retry_count"]:
        text += f"🔄 Попыток: {c['retry_count']}\n"
    if c["error_message"]:
        text += f"⚠️ Ошибка: {c['error_message']}\n"

    if c["text_content"]:
        text += f"\n💬 <b>Текст:</b>\n{c['text_content'][:500]}"
        if len(c["text_content"]) > 500:
            text += "..."
        text += "\n"

    if runs:
        text += f"\n📋 <b>Лог обработки ({len(runs)} запусков):</b>\n"
        for run in runs[-5:]:  # Last 5 runs
            stage_emoji = {"transcribe": "🎙", "extract": "🧠", "validate": "✓", "create": "⚙️", "notify": "🔔"}.get(run["stage"], "📋")
            status_emoji_run = {"started": "🔄", "completed": "✅", "failed": "❌"}.get(run["status"], "❓")
            duration = f" ({run['duration_ms']}мс)" if run["duration_ms"] else ""
            text += f"  {stage_emoji} {status_emoji_run} {run['stage']}{duration}\n"
            if run["error"]:
                text += f"     ⚠️ {run['error'][:100]}\n"

    if links:
        text += "\n🔗 <b>Созданные сущности:</b>\n"
        for link in links:
            type_emoji = {"entry": "📝", "task": "📋", "inbox": "📥"}.get(link["entity_type"], "📦")
            text += f"  {type_emoji} {link['entity_type'].capitalize()} #{link['entity_id']} (уверенность: {link['confidence']:.0%})\n"

    await message.answer(text)


# ─── /retry <uuid> ───
@router.message(Command("retry"))
async def cmd_retry(message: Message) -> None:
    """Retry a failed capture."""
    user_id = message.from_user.id
    args = message.text.split()[1:] if message.text else []

    if not args:
        await message.answer("🔄 Использование: <code>/retry &lt;uuid&gt;</code>")
        return

    uuid = args[0]

    async with get_session_factory()() as session:
        capture_service = CaptureProcessingService(session)
        capture_repo = capture_service.capture_repo

        capture = await capture_repo.get_by_uuid(uuid)
        if not capture:
            await message.answer(f"❌ Захват <code>{uuid}</code> не найден")
            return
        if capture.user_id != user_id:
            await message.answer("❌ Нет доступа к этому захвату")
            return

        if capture.status not in ("failed", "review"):
            await message.answer(f"❌ Нельзя повторить захват в статусе: {capture.status}")
            return

        await capture_service.retry_capture(capture.id)
        await session.commit()

    await message.answer(f"🔄 <b>Повторная обработка запущена</b> для <code>{uuid[:8]}</code>")


# ─── /sync ───
@router.message(Command("sync"))
async def cmd_sync(message: Message) -> None:
    """Trigger immediate capture sync/processing."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        capture_service = CaptureProcessingService(session)
        capture_repo = capture_service.capture_repo

        pending = await capture_repo.get_pending_captures(user_id=user_id, limit=50)

    if not pending:
        await message.answer("✅ <b>Очередь пуста</b>\n\nВсе захваты обработаны.")
        return

    text = f"🔄 <b>Запуск обработки {len(pending)} захватов...</b>\n\n"
    for c in pending[:10]:
        text += f"  • <code>{c.uuid[:8]}</code> ({c.status})\n"
    if len(pending) > 10:
        text += f"  ... и ещё {len(pending) - 10}\n"

    await message.answer(text)

    # Process in background
    async with get_session_factory()() as session:
        capture_service = CaptureProcessingService(session)
        for capture in pending:
            try:
                await capture_service.process_capture(capture.id)
                await session.commit()
            except Exception:
                logger.exception("Sync failed for %s", capture.uuid)
                await session.rollback()

    await message.answer("✅ <b>Синхронизация завершена</b>")


# ─── /screentime ───
@router.message(Command("screentime"))
async def cmd_screentime(message: Message) -> None:
    """Show screen time summary for today."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        service = ScreenTimeService(session)
        today_stats = await service.get_today_stats(user_id)

    if not today_stats:
        await message.answer(
            "📱 <b>Screen Time</b>\n\n"
            "Нет данных за сегодня. Данные появятся после синхронизации с iPhone."
        )
        return

    total_min = today_stats["reported_total_seconds"] // 60
    total_sec = today_stats["reported_total_seconds"] % 60

    text = (
        f"📱 <b>Screen Time — {today_stats['date']}</b>\n\n"
        f"⏱ <b>Всего:</b> {total_min} мин {total_sec} сек\n"
    )

    if today_stats["has_discrepancy"]:
        diff = today_stats["total_difference_seconds"]
        text += f"⚠️ <b>Расхождение:</b> {diff} сек (iOS: {today_stats['reported_total_seconds']}, сумма приложений: {today_stats['app_duration_sum_seconds']})\n"

    text += "\n<b>Топ приложения:</b>\n"
    for i, app in enumerate(today_stats["top_apps"][:5], 1):
        pct = app["percentage"]
        mins = app["duration_seconds"] // 60
        secs = app["duration_seconds"] % 60
        text += f"  {i}. {app['name']} — {mins}м {secs}с ({pct}%)\n"

    if len(today_stats["top_apps"]) > 5:
        text += f"  ... и ещё {len(today_stats['top_apps']) - 5} приложений\n"

    text += "\n<i>Команды: /screentime_today, /screentime_week, /screentime_apps</i>"
    await message.answer(text)


# ─── /screentime_today ───
@router.message(Command("screentime_today"))
async def cmd_screentime_today(message: Message) -> None:
    """Show detailed today's screen time."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        service = ScreenTimeService(session)
        today_stats = await service.get_today_stats(user_id)

    if not today_stats:
        await message.answer("📱 <b>Screen Time</b>\n\nНет данных за сегодня.")
        return

    total_min = today_stats["reported_total_seconds"] // 60
    total_sec = today_stats["reported_total_seconds"] % 60

    text = (
        f"📱 <b>Screen Time — {today_stats['date']} (подробно)</b>\n\n"
        f"⏱ <b>Всего (iOS):</b> {total_min} мин {total_sec} сек\n"
        f"📊 <b>Сумма приложений:</b> {today_stats['app_duration_sum_seconds'] // 60} мин\n"
    )

    if today_stats["has_discrepancy"]:
        text += f"⚠️ <b>Расхождение:</b> {today_stats['total_difference_seconds']} сек\n"

    text += f"🕐 <b>Снимок от:</b> {today_stats['collected_at'][:19].replace('T', ' ')}\n\n"
    text += "<b>Все приложения:</b>\n"

    for i, app in enumerate(today_stats["top_apps"], 1):
        mins = app["duration_seconds"] // 60
        secs = app["duration_seconds"] % 60
        pct = app["percentage"]
        text += f"  {i}. {app['name']} — {mins}м {secs}с ({pct}%)\n"

    await message.answer(text)


# ─── /screentime_week ───
@router.message(Command("screentime_week"))
async def cmd_screentime_week(message: Message) -> None:
    """Show weekly screen time comparison."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        service = ScreenTimeService(session)
        weekly = await service.get_weekly_comparison(user_id)

    current = weekly["current_week"]
    previous = weekly["previous_week"]
    change = weekly["change_pct"]

    cur_total_min = current["total_seconds"] // 60
    prev_total_min = previous["total_seconds"] // 60

    change_emoji = "📈" if (change or 0) > 0 else "📉" if (change or 0) < 0 else "➡️"
    change_str = f"{change:+.1f}%" if change is not None else "нет данных"

    text = (
        f"📊 <b>Screen Time — Недельное сравнение</b>\n\n"
        f"<b>Текущая неделя</b> (с {current['week_start']}):\n"
        f"  ⏱ {cur_total_min} мин ({current['days_with_data']} дней с данными)\n"
        f"  📅 В среднем: {current['avg_daily_minutes']} мин/день\n\n"
        f"<b>Прошлая неделя</b> (с {previous['week_start']}):\n"
        f"  ⏱ {prev_total_min} мин ({previous['days_with_data']} дней с данными)\n"
        f"  📅 В среднем: {previous['avg_daily_minutes']} мин/день\n\n"
        f"{change_emoji} <b>Изменение:</b> {change_str}\n"
    )

    if current["top_apps"]:
        text += "\n<b>Топ приложений за неделю:</b>\n"
        for i, app in enumerate(current["top_apps"][:5], 1):
            text += f"  {i}. {app['name']} — {app['total_minutes']} мин\n"

    await message.answer(text)


# ─── /screentime_apps ───
@router.message(Command("screentime_apps"))
async def cmd_screentime_apps(message: Message) -> None:
    """Show app breakdown for the last 30 days."""
    user_id = message.from_user.id

    async with get_session_factory()() as session:
        service = ScreenTimeService(session)
        apps = await service.get_app_breakdown(user_id, days=30)

    if not apps:
        await message.answer("📱 <b>Screen Time</b>\n\nНет данных за последние 30 дней.")
        return

    text = "📱 <b>Screen Time — Приложения (30 дней)</b>\n\n"

    for i, app in enumerate(apps[:15], 1):
        text += (
            f"  {i}. <b>{app['app_name']}</b>\n"
            f"     ⏱ {app['total_minutes']} мин всего, "
            f"{app['days_present']} дней, "
            f"в среднем {app['avg_daily_seconds']:.0f} сек/день\n"
        )

    if len(apps) > 15:
        text += f"\n... и ещё {len(apps) - 15} приложений"

    await message.answer(text)


# ─── /device_register ───
@router.message(Command("device_register"))
async def cmd_device_register(message: Message) -> None:
    """Register a new device (iPhone or PC). Usage: /device_register [iphone|pc]"""
    user_id = message.from_user.id
    args = message.text.split() if message.text else []
    device_type_arg = args[1].lower() if len(args) > 1 else "iphone"

    if device_type_arg not in ("iphone", "pc"):
        await message.answer(
            "❌ <b>Неверный тип устройства</b>\n\n"
            "Использование: <code>/device_register iphone</code> или <code>/device_register pc</code>"
        )
        return

    device_type = DeviceType.IPHONE if device_type_arg == "iphone" else DeviceType.PC
    device_name = f"{device_type.value.title()} {message.from_user.first_name or 'User'}"

    # Generate one-time code
    import secrets
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    code = f"{'PH' if device_type == DeviceType.IPHONE else 'PC'}-" + "".join(secrets.choice(alphabet) for _ in range(4))
    code_expires = datetime.now(UTC) + timedelta(minutes=10)

    async with get_session_factory()() as session:
        device = Device(
            user_id=user_id,
            device_name=device_name,
            device_type=device_type.value,
            token_hash="",  # Will be set on registration
            token_prefix="",
            pending_code=code,
            code_expires_at=code_expires,
            is_active=False,
        )
        session.add(device)
        await session.commit()
        await session.refresh(device)

    text = (
        f"✅ <b>Код регистрации создан</b>\n\n"
        f"📱 <b>Устройство:</b> {device_name} ({device_type.value})\n"
        f"🔐 <b>Код:</b> <code>{code}</code>\n"
        f"⏰ <b>Действителен:</b> 10 минут\n\n"
        f"<b>Инструкция для ПК:</b>\n"
        f"1. Запустите скрипт <code>pc_activity_monitor.py</code>\n"
        f"2. Введите код когда появится запрос (или скопируйте в буфер обмена)\n"
        f"3. Скрипт сам обменяет код на постоянный токен\n\n"
        f"<b>Для iPhone:</b> добавьте токен в Shortcut после получения."
    )
    await message.answer(text)


def register_handlers(dp) -> None:
    """Register command handlers."""
    dp.include_router(router)