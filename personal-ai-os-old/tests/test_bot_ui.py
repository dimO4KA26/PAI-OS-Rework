"""Tests for Telegram bot keyboards, callback handlers and commands."""
from __future__ import annotations

from datetime import timedelta

import pytest

import app.config
from app.bot.handlers import callbacks as cb
from app.bot.handlers import commands as cmd
from app.bot.keyboards.cards import (
    get_entry_keyboard,
    get_main_menu_keyboard,
    get_task_keyboard,
)
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.models import StatusOption
from app.db.repositories.reminders import ReminderRepository
from app.db.repositories.users import UserRepository
from app.services.entries import EntriesService as EntryService
from app.services.tasks import TaskService


class FakeUser:
    def __init__(self, user_id: int):
        self.id = user_id


class FakeMessage:
    def __init__(self, user_id: int | None = None, text: str = ""):
        self.from_user = FakeUser(user_id) if user_id is not None else None
        self.text = text
        self.message_id = 1
        self.replies: list[tuple[str, object]] = []
        self.answers: list[tuple[str, object]] = []
        self.edits: list[tuple[str, object]] = []
        self.markups: list[object] = []

    async def reply(self, text: str, reply_markup=None):
        self.replies.append((text, reply_markup))

    async def answer(self, text: str, reply_markup=None):
        self.answers.append((text, reply_markup))

    async def edit_text(self, text: str, reply_markup=None):
        self.edits.append((text, reply_markup))

    async def edit_reply_markup(self, reply_markup=None):
        self.markups.append(reply_markup)


class FakeCallback:
    def __init__(self, user_id: int, data: str):
        self.from_user = FakeUser(user_id)
        self.data = data
        self.message = FakeMessage()
        self.answers: list[tuple[str | None, bool]] = []

    async def answer(self, text: str | None = None, show_alert: bool = False):
        self.answers.append((text, show_alert))


def _callback_data(markup) -> list[str]:
    return [button.callback_data for row in markup.inline_keyboard for button in row]


def _button_texts(markup) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


@pytest.fixture
async def bot_db(tmp_path):
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH
    original_backup = settings.BACKUP_DIR
    settings.DATABASE_PATH = tmp_path / "bot.db"
    settings.BACKUP_DIR = tmp_path / "backups"

    await init_db()
    factory = get_session_factory()
    async with factory() as session:
        user = await UserRepository(session).get_or_create_user(12345, timezone="Europe/Chisinau")
        user_id = user.id

    try:
        yield user_id
    finally:
        await close_db()
        settings.DATABASE_PATH = original_db
        settings.BACKUP_DIR = original_backup


def test_keyboard_callback_data_matches_handlers():
    assert _callback_data(get_entry_keyboard(7, "New")) == [
        "entry_status:7:in_progress",
        "entry_delete:7",
        "entry_undo:7",
    ]
    assert _button_texts(get_entry_keyboard(7, "New"))[0] == "✅ В работу"
    assert _callback_data(get_entry_keyboard(7, "In Progress"))[0] == "entry_status:7:done"
    assert _callback_data(get_entry_keyboard(7, "Done"))[0] == "entry_status:7:archived"
    assert _callback_data(get_entry_keyboard(7, "Archived"))[0] == "entry_status:7:new"
    assert _callback_data(get_entry_keyboard(7, "Rejected"))[0] == "entry_status:7:new"

    assert _callback_data(get_task_keyboard(9, "todo")) == [
        "task_done:9",
        "task_remind:9",
        "task_delete:9",
    ]
    assert _callback_data(get_task_keyboard(9, "done")) == [
        "task_undo:9",
        "task_remind:9",
        "task_delete:9",
    ]

    menu_data = _callback_data(get_main_menu_keyboard())
    assert menu_data == [
        "menu_today",
        "menu_tasks",
        "menu_inbox",
        "menu_entries",
        "menu_search",
        "menu_backup",
        "menu_settings",
    ]


async def _entry_status_title(session, entry_id: int, user_id: int) -> str | None:
    entry = await EntryService(session).get_entry(entry_id, user_id)
    if entry is None:
        return None
    if not entry.status_id:
        return "New"
    option = await session.get(StatusOption, entry.status_id)
    return option.title if option else "New"


async def test_entry_callback_flow(bot_db):
    user_id = bot_db
    factory = get_session_factory()
    async with factory() as session:
        entry = await EntryService(session).create_entry(
            user_id=user_id, type="Note", title="Заметка для кнопок"
        )
        entry_id = entry.id

    # New -> In Progress
    callback = FakeCallback(user_id, f"entry_status:{entry_id}:in_progress")
    await cb.cb_entry_status(callback)
    assert callback.answers[-1][0] == "Статус: In Progress"
    assert len(callback.message.markups) == 1
    assert _callback_data(callback.message.markups[-1])[0] == f"entry_status:{entry_id}:done"
    assert _button_texts(callback.message.markups[-1])[0] == "✅ Готово"
    async with factory() as session:
        assert await _entry_status_title(session, entry_id, user_id) == "In Progress"

    # In Progress -> Done, then undo restores In Progress
    await cb.cb_entry_status(FakeCallback(user_id, f"entry_status:{entry_id}:done"))
    async with factory() as session:
        assert await _entry_status_title(session, entry_id, user_id) == "Done"

    undo_cb = FakeCallback(user_id, f"entry_undo:{entry_id}")
    await cb.cb_entry_undo(undo_cb)
    assert undo_cb.answers[-1][1] is False
    async with factory() as session:
        assert await _entry_status_title(session, entry_id, user_id) == "In Progress"

    # Delete -> undo restores
    delete_cb = FakeCallback(user_id, f"entry_delete:{entry_id}")
    await cb.cb_entry_delete(delete_cb)
    assert delete_cb.answers[-1][0] == "Удалено"
    async with factory() as session:
        assert await _entry_status_title(session, entry_id, user_id) is None

    restore_cb = FakeCallback(user_id, f"entry_undo:{entry_id}")
    await cb.cb_entry_undo(restore_cb)
    assert restore_cb.answers[-1][1] is False
    async with factory() as session:
        assert await _entry_status_title(session, entry_id, user_id) == "In Progress"


async def test_task_callback_flow(bot_db):
    user_id = bot_db
    factory = get_session_factory()
    future = utcnow() + timedelta(hours=3)
    async with factory() as session:
        task = await TaskService(session).create_task(
            user_id=user_id, title="Задача для кнопок", due_at=future
        )
        task_id = task.id

    # Complete
    done_cb = FakeCallback(user_id, f"task_done:{task_id}")
    await cb.cb_task_done(done_cb)
    assert done_cb.answers[-1][0] == "✅ Задача выполнена!"
    assert _callback_data(done_cb.message.markups[-1])[0] == f"task_undo:{task_id}"
    assert _button_texts(done_cb.message.markups[-1])[0] == "♻️ Вернуть"

    async with factory() as session:
        task = await TaskService(session).get_task(task_id, user_id)
        assert task.status == "done"
        pending = await ReminderRepository(session).get_user_reminders(
            user_id, status="pending", entity_type="task", entity_id=task_id
        )
        assert pending == []

    # Undo completion -> back to todo, reminders restored
    undo_cb = FakeCallback(user_id, f"task_undo:{task_id}")
    await cb.cb_task_undo(undo_cb)
    assert undo_cb.answers[-1][1] is False
    assert _callback_data(undo_cb.message.markups[-1])[0] == f"task_done:{task_id}"

    async with factory() as session:
        task = await TaskService(session).get_task(task_id, user_id)
        assert task.status == "todo"
        assert task.completed_at is None
        pending = await ReminderRepository(session).get_user_reminders(
            user_id, status="pending", entity_type="task", entity_id=task_id
        )
        assert len(pending) == 2  # at due time and 1 hour before

    # Remind creates another reminder
    remind_cb = FakeCallback(user_id, f"task_remind:{task_id}")
    await cb.cb_task_remind(remind_cb)
    assert remind_cb.answers[-1][0] == "⏰ Напоминание установлено!"
    async with factory() as session:
        pending = await ReminderRepository(session).get_user_reminders(
            user_id, status="pending", entity_type="task", entity_id=task_id
        )
        assert len(pending) == 3

    # Delete cancels reminders and hides task
    delete_cb = FakeCallback(user_id, f"task_delete:{task_id}")
    await cb.cb_task_delete(delete_cb)
    assert delete_cb.answers[-1][0] == "Удалено"
    async with factory() as session:
        assert await TaskService(session).get_task(task_id, user_id) is None
        pending = await ReminderRepository(session).get_user_reminders(
            user_id, status="pending", entity_type="task", entity_id=task_id
        )
        assert pending == []


async def test_undo_command_restores_deleted_task_and_reminders(bot_db):
    user_id = bot_db
    factory = get_session_factory()
    async with factory() as session:
        task = await TaskService(session).create_task(
            user_id=user_id,
            title="Задача для /undo",
            due_at=utcnow() + timedelta(hours=2),
        )
        task_id = task.id
        await TaskService(session).delete_task(task_id, user_id)

    message = FakeMessage(user_id, "/undo")
    await cmd.cmd_undo(message)
    assert "Отменено" in message.answers[-1][0]

    async with factory() as session:
        task = await TaskService(session).get_task(task_id, user_id)
        assert task is not None
        assert task.deleted_at is None
        pending = await ReminderRepository(session).get_user_reminders(
            user_id, status="pending", entity_type="task", entity_id=task_id
        )
        assert len(pending) == 2


async def test_backup_command_and_callback_create_files(bot_db, tmp_path):
    user_id = bot_db
    settings = app.config.get_settings()
    backup_dir = tmp_path / "backups"

    message = FakeMessage(user_id, "/backup")
    await cmd.cmd_backup(message)
    assert "Бэкап создан" in message.answers[-1][0]
    assert list(backup_dir.glob("*.db"))
    assert list(backup_dir.glob("*.json"))

    factory = get_session_factory()
    async with factory() as session:
        await EntryService(session).create_entry(user_id=user_id, type="Note", title="Для бэкапа")

    callback = FakeCallback(user_id, "menu_backup")
    await cb.cb_menu_backup(callback)
    assert "Бэкап создан" in callback.message.edits[-1][0]
    assert list(backup_dir.glob("*.db"))
    assert list(backup_dir.glob("*.json"))


async def test_main_menu_callbacks(bot_db):
    user_id = bot_db
    factory = get_session_factory()
    async with factory() as session:
        await EntryService(session).create_entry(user_id=user_id, type="Note", title="Меню-заметка")
        await TaskService(session).create_task(
            user_id=user_id, title="Меню-задача", due_at=utcnow() + timedelta(hours=1)
        )

    for data in (
        "menu_today",
        "menu_tasks",
        "menu_inbox",
        "menu_entries",
        "menu_search",
        "menu_settings",
    ):
        callback = FakeCallback(user_id, data)
        handler = {
            "menu_today": cb.cb_menu_today,
            "menu_tasks": cb.cb_menu_tasks,
            "menu_inbox": cb.cb_menu_inbox,
            "menu_entries": cb.cb_menu_entries,
            "menu_search": cb.cb_menu_search,
            "menu_settings": cb.cb_menu_settings,
        }[data]
        await handler(callback)
        assert callback.message.edits, f"{data} did not edit the menu message"
        assert callback.message.edits[-1][1] is not None, f"{data} returned no keyboard"
        assert _callback_data(callback.message.edits[-1][1]) == _callback_data(get_main_menu_keyboard())

    cancel_cb = FakeCallback(user_id, "cancel")
    await cb.cb_cancel(cancel_cb)
    assert "Отменено" in cancel_cb.message.edits[-1][0]
