"""Backup Service - SQLite backup and JSON export."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utcnow
from app.db.engine import backup_database
from app.db.models import (
    ActionLog,
    AIMemory,
    Capture,
    CaptureEntityLink,
    CaptureProcessingRun,
    Device,
    Entry,
    Project,
    Reminder,
    StatusOption,
    Task,
    TemporaryAsset,
    User,
)

logger = logging.getLogger(__name__)


class BackupService:
    """Service for creating database backups and exports."""

    def __init__(self, session: AsyncSession):
        from app.config import get_settings

        self.session = session
        self._settings = get_settings()
        self.backup_dir = Path(self._settings.BACKUP_DIR)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.capture_dir = Path(self._settings.CAPTURE_STORAGE_DIR)

    async def create_sqlite_backup(self, name: str | None = None) -> Path:
        """Create a consistent SQLite backup using online backup API."""
        timestamp = utcnow().strftime("%Y%m%d_%H%M%S")
        filename = name or f"backup_{timestamp}.db"
        backup_path = self.backup_dir / filename

        await backup_database(backup_path)
        logger.info("Created SQLite backup: %s", backup_path)
        return backup_path

    async def create_full_backup(self, name: str | None = None) -> Path:
        """Create a full backup archive including database, captures, and manifest."""
        timestamp = utcnow().strftime("%Y%m%d_%H%M%S")
        filename = name or f"full_backup_{timestamp}.tar.gz"
        backup_path = self.backup_dir / filename

        # First create SQLite backup
        db_backup = await self.create_sqlite_backup(f"db_{timestamp}.db")

        # Collect capture manifest
        capture_manifest = await self._collect_capture_manifest()

        # Create tar.gz archive
        def _create_archive() -> None:
            with tarfile.open(backup_path, "w:gz") as tar:
                # Add database
                tar.add(db_backup, arcname="personal_ai_os.db")
                # Add capture manifest
                import json
                manifest_json = json.dumps(capture_manifest, ensure_ascii=False, indent=2)
                manifest_bytes = manifest_json.encode("utf-8")
                import io
                manifest_info = tarfile.TarInfo(name="capture_manifest.json")
                manifest_info.size = len(manifest_bytes)
                tar.addfile(manifest_info, io.BytesIO(manifest_bytes))
                # Add capture files (if directory exists)
                if self.capture_dir.exists():
                    for file_path in self.capture_dir.rglob("*"):
                        if file_path.is_file():
                            arcname = f"captures/{file_path.relative_to(self.capture_dir)}"
                            tar.add(file_path, arcname=arcname)

        await asyncio.to_thread(_create_archive)

        # Clean up temporary db backup
        try:
            db_backup.unlink()
        except OSError:
            pass

        logger.info("Created full backup: %s", backup_path)
        return backup_path

    async def _collect_capture_manifest(self) -> dict[str, Any]:
        """Collect manifest of all captures with SHA256 verification."""
        captures = await self.session.execute(select(Capture).order_by(Capture.captured_at))
        manifest = {
            "created_at": utcnow().isoformat(),
            "capture_count": 0,
            "total_size": 0,
            "captures": [],
        }

        for capture in captures.scalars().all():
            if capture.original_path:
                abs_path = self.capture_dir / capture.original_path
                file_sha256 = None
                if abs_path.exists():
                    file_sha256 = await asyncio.to_thread(self._compute_sha256, abs_path)

                cap_info = {
                    "uuid": capture.uuid,
                    "source": capture.source,
                    "status": capture.status,
                    "captured_at": capture.captured_at.isoformat() if capture.captured_at else None,
                    "original_filename": capture.original_filename,
                    "original_path": capture.original_path,
                    "original_size": capture.original_size,
                    "original_sha256": capture.original_sha256,
                    "verified_sha256": file_sha256,
                    "sha256_match": file_sha256 == capture.original_sha256 if file_sha256 and capture.original_sha256 else None,
                    "duration_seconds": capture.duration_seconds,
                    "mime_type": capture.mime_type,
                }
                manifest["captures"].append(cap_info)
                manifest["capture_count"] += 1
                if capture.original_size:
                    manifest["total_size"] += capture.original_size

        return manifest

    @staticmethod
    def _compute_sha256(path: Path) -> str:
        """Compute SHA256 of a file."""
        sha256 = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                sha256.update(chunk)
        return sha256.hexdigest()

    async def create_json_export(self, user_id: int, name: str | None = None) -> Path:
        """Create JSON export of user data (no secrets)."""
        timestamp = utcnow().strftime("%Y%m%d_%H%M%S")
        filename = name or f"export_{user_id}_{timestamp}.json"
        export_path = self.backup_dir / filename

        data = await self._collect_user_data(user_id)

        def _write_json(path: Path, data: dict[str, Any]) -> None:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2, default=str)

        await asyncio.to_thread(_write_json, export_path, data)

        logger.info("Created JSON export: %s", export_path)
        return export_path

    async def _collect_user_data(self, user_id: int) -> dict[str, Any]:
        """Collect all user data for export."""
        # Get user
        user = await self.session.get(User, user_id)

        # Get all entities
        entries = await self.session.execute(
            select(Entry).where(Entry.user_id == user_id, Entry.deleted_at.is_(None))
        )
        tasks = await self.session.execute(
            select(Task).where(Task.user_id == user_id, Task.deleted_at.is_(None))
        )
        projects = await self.session.execute(
            select(Project).where(Project.user_id == user_id, Project.deleted_at.is_(None))
        )
        memories = await self.session.execute(
            select(AIMemory).where(AIMemory.user_id == user_id, AIMemory.deleted_at.is_(None))
        )
        reminders = await self.session.execute(
            select(Reminder).where(Reminder.user_id == user_id)
        )
        assets = await self.session.execute(
            select(TemporaryAsset).where(TemporaryAsset.user_id == user_id, TemporaryAsset.deleted_at.is_(None))
        )
        actions = await self.session.execute(
            select(ActionLog).where(ActionLog.actor != "system").order_by(ActionLog.created_at.desc()).limit(1000)
        )
        statuses = await self.session.execute(
            select(StatusOption).where(StatusOption.active == True)
        )
        # Capture-related data
        captures = await self.session.execute(
            select(Capture).where(Capture.user_id == user_id).order_by(Capture.captured_at)
        )
        devices = await self.session.execute(
            select(Device).where(Device.user_id == user_id).order_by(Device.created_at)
        )
        capture_links = await self.session.execute(
            select(CaptureEntityLink).join(Capture).where(Capture.user_id == user_id)
        )
        capture_runs = await self.session.execute(
            select(CaptureProcessingRun).join(Capture).where(Capture.user_id == user_id).order_by(CaptureProcessingRun.started_at)
        )

        return {
            "exported_at": utcnow().isoformat(),
            "user": user.to_dict() if user else None,
            "entries": [e.to_dict() for e in entries.scalars().all()],
            "tasks": [t.to_dict() for t in tasks.scalars().all()],
            "projects": [p.to_dict() for p in projects.scalars().all()],
            "memories": [m.to_dict() for m in memories.scalars().all()],
            "reminders": [r.to_dict() for r in reminders.scalars().all()],
            "assets": [a.to_dict() for a in assets.scalars().all()],
            "action_log": [a.to_dict() for a in actions.scalars().all()],
            "status_options": [s.to_dict() for s in statuses.scalars().all()],
            "captures": [c.to_dict() for c in captures.scalars().all()],
            "devices": [d.to_dict() for d in devices.scalars().all()],
            "capture_entity_links": [l.to_dict() for l in capture_links.scalars().all()],
            "capture_processing_runs": [r.to_dict() for r in capture_runs.scalars().all()],
        }

    async def list_backups(self) -> list[dict[str, Any]]:
        """List available backup files."""
        backups = []
        for path in sorted(self.backup_dir.glob("*.db"), reverse=True):
            stat = path.stat()
            backups.append({
                "name": path.name,
                "path": str(path),
                "size_bytes": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            })
        for path in sorted(self.backup_dir.glob("*.json"), reverse=True):
            stat = path.stat()
            backups.append({
                "name": path.name,
                "path": str(path),
                "size_bytes": stat.st_size,
                "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
            })
        return backups

    async def restore_from_backup(self, backup_path: Path) -> bool:
        """Restore database from backup (requires app restart)."""
        if not backup_path.exists():
            logger.error("Backup file not found: %s", backup_path)
            return False

        # This is a destructive operation - in production you'd want more safeguards
        from app.config import get_settings

        target_path = Path(get_settings().DATABASE_PATH)
        target_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            shutil.copy2(backup_path, target_path)
            logger.info("Restored database from: %s", backup_path)
            return True
        except (OSError, shutil.Error) as e:
            logger.error("Failed to restore backup: %s", e)
            return False

    async def cleanup_old_backups(self, keep_count: int = 10) -> int:
        """Delete old backups, keeping only the most recent N."""
        backups = await self.list_backups()
        if len(backups) <= keep_count:
            return 0

        deleted = 0
        for backup in backups[keep_count:]:
            try:
                os.remove(backup["path"])
                deleted += 1
                logger.info("Deleted old backup: %s", backup["name"])
            except OSError as e:
                logger.warning("Failed to delete backup %s: %s", backup["name"], e)

        return deleted