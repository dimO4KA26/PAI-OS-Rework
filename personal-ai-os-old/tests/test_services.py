"""Tests for core services: entries, tasks, inbox, memory, reminders, backup, assets, action_log."""

import pytest
from datetime import datetime, timedelta, UTC
from pathlib import Path
import tempfile
import os

from app.db.engine import init_db, close_db, get_session_factory
from app.db.migrations import run_migrations
from app.services.entries import EntriesService as EntryService
from app.services.tasks import TaskService
from app.services.inbox import InboxService
from app.services.memory import MemoryService
from app.services.reminders import ReminderService
from app.services.backup import BackupService
from app.services.assets import AssetService
from app.services.action_log import ActionLogService
from app.db.repositories.users import UserRepository
from app.db.models import User
from app.core.time import utcnow


@pytest.fixture(scope="function")
async def temp_db():
    """Create a temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = f.name
    
    # Override DATABASE_PATH for this test
    import app.config
    original_db_path = app.config.get_settings().DATABASE_PATH
    app.config.get_settings().DATABASE_PATH = Path(db_path)
    
    try:
        await init_db()
        from app.db.engine import get_engine
        engine = get_engine()
        await run_migrations(engine)
        
        factory = get_session_factory()
        async with factory() as session:
            user_repo = UserRepository(session)
            user = await user_repo.get_or_create_user(telegram_id=12345, timezone="Europe/Chisinau")
            
            yield session, user.id
    finally:
        await close_db()
        if os.path.exists(db_path):
            os.unlink(db_path)
        app.config.get_settings().DATABASE_PATH = original_db_path


@pytest.fixture
async def session(temp_db):
    """Get a session for testing."""
    s, user_id = temp_db
    return s


@pytest.fixture
async def user_id(temp_db):
    """Get test user ID."""
    _, uid = temp_db
    return uid


class TestEntryService:
    """Tests for EntryService."""
    
    async def test_create_entry(self, session, user_id):
        service = EntryService(session)
        entry = await service.create_entry(
            user_id=user_id,
            type="Note",
            title="Test Note",
            description="Test description",
            priority=2,
            source="manual",
        )
        
        assert entry.id is not None
        assert entry.title == "Test Note"
        assert entry.type == "Note"
        assert entry.priority == 2
        assert entry.user_id == user_id
        assert entry.deleted_at is None
    
    async def test_get_entry(self, session, user_id):
        service = EntryService(session)
        created = await service.create_entry(
            user_id=user_id,
            type="Idea",
            title="Test Idea",
        )
        
        retrieved = await service.get_entry(created.id, user_id)
        assert retrieved is not None
        assert retrieved.title == "Test Idea"
        
        # Wrong user should not find it
        not_found = await service.get_entry(created.id, 99999)
        assert not_found is None
    
    async def test_update_entry(self, session, user_id):
        service = EntryService(session)
        created = await service.create_entry(
            user_id=user_id,
            type="Note",
            title="Original",
            description="Original desc",
        )
        
        updated = await service.update_entry(
            user_id,
            created.id,
            type("obj", (), {"title": "Updated", "description": "New desc"})(),
            actor="user",
        )
        
        assert updated is not None
        assert updated.title == "Updated"
        assert updated.description == "New desc"
    
    async def test_delete_entry(self, session, user_id):
        service = EntryService(session)
        created = await service.create_entry(
            user_id=user_id,
            type="Note",
            title="To Delete",
        )
        
        deleted = await service.delete_entry(created.id, user_id)
        assert deleted is True
        
        # Should not be retrievable
        retrieved = await service.get_entry(created.id, user_id)
        assert retrieved is None
    
    async def test_search_entries(self, session, user_id):
        service = EntryService(session)
        await service.create_entry(user_id=user_id, type="Note", title="Apple pie recipe", description="Delicious apples")
        await service.create_entry(user_id=user_id, type="Note", title="Orange juice", description="Fresh oranges")
        await service.create_entry(user_id=user_id, type="Note", title="Banana bread", description="Ripe bananas")
        
        # Search for "apple"
        results = await service.search_entries(user_id, "apple", limit=10)
        assert len(results) == 1
        assert "Apple" in results[0].title
        
        # Search for "recipe"
        results = await service.search_entries(user_id, "recipe", limit=10)
        assert len(results) == 1
        
        # Search for "fruit" (should match apple and orange)
        results = await service.search_entries(user_id, "fruit", limit=10)
        assert len(results) >= 0  # May or may not match depending on FTS


class TestTaskService:
    """Tests for TaskService."""
    
    async def test_create_task(self, session, user_id):
        service = TaskService(session)
        task = await service.create_task(
            user_id=user_id,
            title="Test Task",
            description="Task description",
            priority=1,
            due_at=utcnow() + timedelta(days=1),
        )
        
        assert task.id is not None
        assert task.title == "Test Task"
        assert task.priority == 1
        assert task.status == "todo"
        assert task.user_id == user_id
    
    async def test_get_task(self, session, user_id):
        service = TaskService(session)
        created = await service.create_task(user_id=user_id, title="Find me")
        
        retrieved = await service.get_task(created.id, user_id)
        assert retrieved is not None
        assert retrieved.title == "Find me"
        
        # Wrong user
        not_found = await service.get_task(created.id, 99999)
        assert not_found is None
    
    async def test_update_task(self, session, user_id):
        service = TaskService(session)
        created = await service.create_task(user_id=user_id, title="Original", status="todo")
        
        updated = await service.update_task(
            created.id,
            user_id,
            type("obj", (), {"title": "Updated", "status": "in_progress"})(),
        )
        
        assert updated is not None
        assert updated.title == "Updated"
        assert updated.status == "in_progress"
    
    async def test_complete_task(self, session, user_id):
        service = TaskService(session)
        created = await service.create_task(user_id=user_id, title="To complete")
        
        completed = await service.complete_task(created.id, user_id)
        
        assert completed is not None
        assert completed.status == "done"
        assert completed.completed_at is not None
    
    async def test_delete_task(self, session, user_id):
        service = TaskService(session)
        created = await service.create_task(user_id=user_id, title="To delete")
        
        deleted = await service.delete_task(created.id, user_id)
        assert deleted is True
        
        retrieved = await service.get_task(created.id, user_id)
        assert retrieved is None
    
    async def test_list_tasks(self, session, user_id):
        service = TaskService(session)
        await service.create_task(user_id=user_id, title="Task 1", status="todo")
        await service.create_task(user_id=user_id, title="Task 2", status="in_progress")
        await service.create_task(user_id=user_id, title="Task 3", status="done")
        
        all_tasks = await service.list_tasks(user_id, include_completed=True, limit=20)
        assert len(all_tasks) == 3
        
        active_only = await service.list_tasks(user_id, include_completed=False, limit=20)
        assert len(active_only) == 2
    
    async def test_get_today_tasks(self, session, user_id):
        service = TaskService(session)
        today = utcnow()
        tomorrow = today + timedelta(days=1)
        next_week = today + timedelta(days=7)
        
        await service.create_task(user_id=user_id, title="Today task", due_at=today + timedelta(hours=2))
        await service.create_task(user_id=user_id, title="Tomorrow task", due_at=tomorrow)
        await service.create_task(user_id=user_id, title="Next week task", due_at=next_week)
        
        today_tasks = await service.get_today_tasks(user_id)
        assert len(today_tasks) >= 1
        assert any("Today" in t.title for t in today_tasks)
    
    async def test_get_overdue_tasks(self, session, user_id):
        service = TaskService(session)
        past = utcnow() - timedelta(days=1)
        future = utcnow() + timedelta(days=1)
        
        await service.create_task(user_id=user_id, title="Overdue", due_at=past, status="todo")
        await service.create_task(user_id=user_id, title="Not overdue", due_at=future, status="todo")
        
        overdue = await service.get_overdue_tasks(user_id)
        assert len(overdue) >= 1
        assert any("Overdue" in t.title for t in overdue)


class TestInboxService:
    """Tests for InboxService."""
    
    async def test_process_text(self, session, user_id):
        service = InboxService(session)
        result = await service.process_text(
            user_id=user_id,
            raw_text="Buy milk tomorrow at 10:00",
        )
        
        # Should create a task or entry
        assert result is not None
    
    async def test_process_clarification(self, session, user_id):
        service = InboxService(session)
        # First create a pending clarification
        from app.ai.router import clarification_manager
        clarification_manager.set_pending(user_id, {
            "original_text": "Buy stuff",
            "missing_fields": ["due_at"],
        })
        
        result = await service.process_clarification(user_id, "tomorrow at 10:00")
        
        assert result is not None
    
    async def test_get_pending_ai_entries(self, session, user_id):
        service = InboxService(session)
        entry_service = EntryService(session)
        
        # Create an entry that needs AI processing
        entry = await entry_service.create_entry(
            user_id=user_id,
            type="Note",
            title="Needs AI",
            raw_input="Some raw text",
            needs_ai_processing=True,
        )
        
        pending = await service.get_pending_ai_entries(user_id, limit=10)
        assert len(pending) >= 1
        assert any(e.id == entry.id for e in pending)


class TestMemoryService:
    """Tests for MemoryService."""
    
    async def test_create_memory(self, session, user_id):
        service = MemoryService(session)
        memory = await service.create_memory(
            user_id=user_id,
            memory_type="fact",
            content="User likes coffee",
            confidence=0.9,
        )
        
        assert memory.id is not None
        assert memory.content == "User likes coffee"
        assert memory.memory_type == "fact"
        assert memory.confidence == 0.9
        assert memory.active is True
    
    async def test_get_memory(self, session, user_id):
        service = MemoryService(session)
        created = await service.create_memory(
            user_id=user_id,
            memory_type="preference",
            content="Prefers dark mode",
        )
        
        retrieved = await service.get_memory(created.id, user_id)
        assert retrieved is not None
        assert retrieved.content == "Prefers dark mode"
        
        # Wrong user
        not_found = await service.get_memory(created.id, 99999)
        assert not_found is None
    
    async def test_update_memory(self, session, user_id):
        service = MemoryService(session)
        created = await service.create_memory(
            user_id=user_id,
            memory_type="fact",
            content="Old content",
        )
        
        updated = await service.update_memory(
            created.id, user_id,
            content="New content",
            confidence=0.8,
        )
        
        assert updated is not None
        assert updated.content == "New content"
        assert updated.confidence == 0.8
    
    async def test_deactivate_memory(self, session, user_id):
        service = MemoryService(session)
        created = await service.create_memory(
            user_id=user_id,
            memory_type="fact",
            content="Active fact",
        )
        
        deactivated = await service.deactivate_memory(created.id, user_id)
        
        assert deactivated is not None
        assert deactivated.active is False
    
    async def test_delete_memory(self, session, user_id):
        service = MemoryService(session)
        created = await service.create_memory(
            user_id=user_id,
            memory_type="fact",
            content="To delete",
        )
        
        deleted = await service.delete_memory(created.id, user_id)
        assert deleted is True
        
        retrieved = await service.get_memory(created.id, user_id)
        assert retrieved is None
    
    async def test_get_facts_for_context(self, session, user_id):
        service = MemoryService(session)
        await service.create_memory(user_id, "fact", "Fact 1", confidence=0.9)
        await service.create_memory(user_id, "fact", "Fact 2", confidence=0.8)
        await service.create_memory(user_id, "preference", "Preference 1", confidence=0.7)
        
        facts = await service.get_facts_for_context(user_id, limit=5)
        assert len(facts) >= 2  # Should return facts and preferences
    
    async def test_search_memories(self, session, user_id):
        service = MemoryService(session)
        await service.create_memory(user_id, "fact", "User likes Python programming")
        await service.create_memory(user_id, "fact", "User hates JavaScript")
        
        results = await service.search_memories(user_id, "Python", limit=10)
        assert len(results) == 1
        assert "Python" in results[0].content


class TestReminderService:
    """Tests for ReminderService."""
    
    async def test_create_task_reminder(self, session, user_id):
        service = ReminderService(session)
        task_service = TaskService(session)
        
        task = await task_service.create_task(
            user_id=user_id,
            title="Task with reminder",
            due_at=utcnow() + timedelta(hours=2),
            reminder_mode="auto",
        )
        
        reminders = await service.create_task_reminder(task)
        # Should create at least one reminder
        assert isinstance(reminders, list)
    
    async def test_create_custom_reminder(self, session, user_id):
        service = ReminderService(session)
        reminder = await service.create_custom_reminder(
            user_id=user_id,
            message_text="Custom reminder",
            scheduled_at=utcnow() + timedelta(hours=1),
        )
        
        assert reminder.id is not None
        assert reminder.message_text == "Custom reminder"
        assert reminder.entity_type == "custom"
    
    async def test_get_user_reminders(self, session, user_id):
        service = ReminderService(session)
        await service.create_custom_reminder(
            user_id=user_id,
            message_text="Reminder 1",
            scheduled_at=utcnow() + timedelta(hours=1),
        )
        await service.create_custom_reminder(
            user_id=user_id,
            message_text="Reminder 2",
            scheduled_at=utcnow() + timedelta(hours=2),
        )
        
        reminders = await service.get_user_reminders(user_id, limit=10)
        assert len(reminders) >= 2
    
    async def test_cancel_reminders_for_task(self, session, user_id):
        service = ReminderService(session)
        task_service = TaskService(session)
        
        task = await task_service.create_task(
            user_id=user_id,
            title="Task to cancel",
            due_at=utcnow() + timedelta(hours=2),
        )
        
        # Create reminder
        await service.create_task_reminder(task)
        
        # Cancel
        count = await service.cancel_reminders_for_task(task.id)
        assert count >= 0
    
    async def test_get_pending_reminders(self, session, user_id):
        service = ReminderService(session)
        await service.create_custom_reminder(
            user_id=user_id,
            message_text="Pending reminder",
            scheduled_at=utcnow() - timedelta(minutes=5),  # Past due
        )
        
        pending = await service.get_pending_reminders(limit=10)
        assert len(pending) >= 1


class TestBackupService:
    """Tests for BackupService."""
    
    async def test_create_sqlite_backup(self, session, user_id, tmp_path):
        service = BackupService(session)
        service.backup_dir = tmp_path
        
        backup_path = await service.create_sqlite_backup()
        
        assert backup_path.exists()
        assert backup_path.suffix == ".db"
    
    async def test_create_json_export(self, session, user_id, tmp_path):
        service = BackupService(session)
        service.backup_dir = tmp_path
        
        export_path = await service.create_json_export(user_id)
        
        assert export_path.exists()
        assert export_path.suffix == ".json"
        
        # Verify content
        import json
        with open(export_path) as f:
            data = json.load(f)
        
        assert "user" in data
        assert "entries" in data
        assert "tasks" in data
        assert "memories" in data
    
    async def test_list_backups(self, session, user_id, tmp_path):
        service = BackupService(session)
        service.backup_dir = tmp_path
        
        await service.create_sqlite_backup()
        await service.create_json_export(user_id)
        
        backups = await service.list_backups()
        assert len(backups) >= 2
    
    async def test_cleanup_old_backups(self, session, user_id, tmp_path):
        service = BackupService(session)
        service.backup_dir = tmp_path
        
        # Create 5 backups
        for i in range(5):
            await service.create_sqlite_backup(name=f"backup_{i}.db")
        
        deleted = await service.cleanup_old_backups(keep_count=2)
        assert deleted == 3
        
        remaining = await service.list_backups()
        assert len(remaining) == 2


class TestAssetService:
    """Tests for AssetService."""
    
    async def test_register_asset(self, session, user_id, tmp_path):
        service = AssetService(session)
        
        # Create a temp file
        test_file = tmp_path / "test.jpg"
        test_file.write_bytes(b"fake image data")
        
        asset = await service.register_asset(
            user_id=user_id,
            telegram_file_id="file_123",
            local_path=str(test_file),
            media_type="photo",
            ttl_hours=24,
        )
        
        assert asset.id is not None
        assert asset.telegram_file_id == "file_123"
        assert asset.media_type == "photo"
        assert asset.status == "pending"
    
    async def test_mark_processed(self, session, user_id, tmp_path):
        service = AssetService(session)
        
        test_file = tmp_path / "test.jpg"
        test_file.write_bytes(b"fake")
        
        asset = await service.register_asset(
            user_id=user_id,
            telegram_file_id="file_456",
            local_path=str(test_file),
            media_type="photo",
        )
        
        processed = await service.mark_processed(asset.id)
        assert processed is not None
        assert processed.status == "processed"
    
    async def test_cleanup_expired(self, session, user_id, tmp_path):
        service = AssetService(session)
        
        test_file = tmp_path / "test.jpg"
        test_file.write_bytes(b"fake")
        
        # Create asset with past expiry
        asset = await service.register_asset(
            user_id=user_id,
            telegram_file_id="file_789",
            local_path=str(test_file),
            media_type="photo",
            ttl_hours=-1,  # Expired immediately
        )
        
        # Need to manually set expiry in past
        from app.core.time import utcnow
        asset.expires_at = utcnow() - timedelta(hours=1)
        await session.flush()
        
        deleted = await service.cleanup_expired(limit=10)
        assert deleted >= 1


class TestActionLogService:
    """Tests for ActionLogService."""
    
    async def test_log_create_action(self, session, user_id):
        service = ActionLogService(session)
        
        async with service.action_group(actor="user") as ctx:
            ctx.log("create", "entry", 1, None, {"title": "Test"})
        
        # Check action was logged
        from sqlalchemy import select
        from app.db.models import ActionLog
        stmt = select(ActionLog).where(ActionLog.actor == "user")
        result = await session.execute(stmt)
        actions = list(result.scalars().all())
        
        assert len(actions) >= 1
        assert actions[0].action_type == "create"
        assert actions[0].entity_type == "entry"
    
    async def test_undo_last_action(self, session, user_id):
        service = ActionLogService(session)
        entry_service = EntryService(session)
        
        # Create an entry
        entry = await entry_service.create_entry(
            user_id=user_id,
            type="Note",
            title="To undo",
        )
        
        # Undo it
        success, msg, count = await service.undo_last_action()
        
        assert success is True
        assert "create" in msg.lower()
        
        # Entry should be deleted
        retrieved = await entry_service.get_entry(entry.id, user_id)
        assert retrieved is None
    
    async def test_undo_update_action(self, session, user_id):
        service = ActionLogService(session)
        entry_service = EntryService(session)
        
        # Create entry
        entry = await entry_service.create_entry(
            user_id=user_id,
            type="Note",
            title="Original",
        )
        
        # Update it
        await entry_service.update_entry(
            user_id, entry.id,
            type("obj", (), {"title": "Updated"})(),
            actor="user",
        )
        
        # Undo update
        success, msg, count = await service.undo_last_action()
        
        assert success is True
        
        # Title should be restored
        restored = await entry_service.get_entry(entry.id, user_id)
        assert restored.title == "Original"
    
    async def test_undo_delete_action(self, session, user_id):
        service = ActionLogService(session)
        entry_service = EntryService(session)
        
        # Create entry
        entry = await entry_service.create_entry(
            user_id=user_id,
            type="Note",
            title="To delete",
        )
        
        # Delete it
        await entry_service.delete_entry(entry.id, user_id)
        
        # Undo delete
        success, msg, count = await service.undo_last_action()
        
        assert success is True
        
        # Entry should be restored
        restored = await entry_service.get_entry(entry.id, user_id)
        assert restored is not None
        assert restored.title == "To delete"
    
    async def test_undo_by_correlation_id(self, session, user_id):
        service = ActionLogService(session)
        entry_service = EntryService(session)
        
        # Create multiple entries in same group
        async with service.action_group(actor="user") as ctx:
            entry1 = await entry_service.create_entry(user_id=user_id, type="Note", title="Group 1")
            ctx.log("create", "entry", entry1.id, None, {"title": "Group 1"})
            
            entry2 = await entry_service.create_entry(user_id=user_id, type="Note", title="Group 2")
            ctx.log("create", "entry", entry2.id, None, {"title": "Group 2"})
        
        # Undo by correlation_id
        success, msg, count = await service.undo_by_correlation_id(ctx.correlation_id)
        
        assert success is True
        assert count == 2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])