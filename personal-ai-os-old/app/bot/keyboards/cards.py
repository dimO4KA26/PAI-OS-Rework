"""Inline keyboards for entries, tasks, and menus."""
from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder


def get_webapp_url() -> str | None:
    """Return the public HTTPS Mini App URL when configured."""
    from app.config import get_settings

    base = (get_settings().PUBLIC_URL or "").strip().rstrip("/")
    if base.startswith("https://"):
        return f"{base}/app2/"
    return None

# Entry status title -> (callback status key for the next status, button label)
ENTRY_STATUS_NEXT: dict[str, tuple[str, str]] = {
    "New": ("in_progress", "✅ В работу"),
    "In Progress": ("done", "✅ Готово"),
    "Done": ("archived", "📦 В архив"),
    "Archived": ("new", "♻️ Восстановить"),
    "Rejected": ("new", "♻️ Восстановить"),
}

# Callback status key -> StatusOption title
ENTRY_STATUS_TITLES: dict[str, str] = {
    "new": "New",
    "in_progress": "In Progress",
    "done": "Done",
    "archived": "Archived",
}


def get_entry_keyboard(entry_id: int, status: str = "New") -> InlineKeyboardMarkup:
    """Keyboard for entry actions."""
    builder = InlineKeyboardBuilder()

    next_key, label = ENTRY_STATUS_NEXT.get(status, ("in_progress", "✅ В работу"))
    builder.button(text=label, callback_data=f"entry_status:{entry_id}:{next_key}")
    builder.button(text="🗑 Удалить", callback_data=f"entry_delete:{entry_id}")
    builder.button(text="↩️ Отменить", callback_data=f"entry_undo:{entry_id}")

    builder.adjust(1, 2)
    return builder.as_markup()


def get_task_keyboard(task_id: int, status: str = "todo") -> InlineKeyboardMarkup:
    """Keyboard for task actions."""
    builder = InlineKeyboardBuilder()

    if status != "done":
        builder.button(text="✅ Выполнено", callback_data=f"task_done:{task_id}")
    else:
        builder.button(text="♻️ Вернуть", callback_data=f"task_undo:{task_id}")

    builder.button(text="⏰ Напоминание", callback_data=f"task_remind:{task_id}")
    builder.button(text="🗑 Удалить", callback_data=f"task_delete:{task_id}")

    builder.adjust(1, 2)
    return builder.as_markup()


def get_main_menu_keyboard() -> InlineKeyboardMarkup:
    """Main menu keyboard."""
    builder = InlineKeyboardBuilder()
    webapp_url = get_webapp_url()
    if webapp_url:
        builder.button(text="🚀 Открыть приложение", web_app=WebAppInfo(url=webapp_url))
    builder.button(text="📅 Сегодня", callback_data="menu_today")
    builder.button(text="📋 Задачи", callback_data="menu_tasks")
    builder.button(text="📥 Входящие", callback_data="menu_inbox")
    builder.button(text="📝 Записи", callback_data="menu_entries")
    builder.button(text="🔍 Поиск", callback_data="menu_search")
    builder.button(text="💾 Бэкап", callback_data="menu_backup")
    builder.button(text="⚙️ Настройки", callback_data="menu_settings")
    builder.adjust(1, 2, 2, 2, 1) if webapp_url else builder.adjust(2, 2, 2, 1)
    return builder.as_markup()


def get_pagination_keyboard(
    current_page: int,
    total_pages: int,
    base_callback: str,
) -> InlineKeyboardMarkup:
    """Pagination keyboard for lists."""
    builder = InlineKeyboardBuilder()

    if current_page > 1:
        builder.button(text="◀️ Назад", callback_data=f"{base_callback}:{current_page - 1}")

    builder.button(text=f"{current_page}/{total_pages}", callback_data="noop")

    if current_page < total_pages:
        builder.button(text="Вперед ▶️", callback_data=f"{base_callback}:{current_page + 1}")

    builder.adjust(3)
    return builder.as_markup()
