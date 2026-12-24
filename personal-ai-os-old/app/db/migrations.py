"""Database migrations and schema initialization (SQLite + FTS5)."""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import Base

logger = logging.getLogger(__name__)

# Current schema version
SCHEMA_VERSION = 11

MIGRATIONS: dict[int, str] = {
    1: """
-- ============================================================
-- Migration 1: Initial schema with FTS5 and triggers
-- ============================================================

-- ─── FTS5 Virtual Table for Entries ───
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    title,
    description,
    tags_text,
    personal_notes,
    details_text,
    entry_id UNINDEXED,
    tokenize='porter unicode61'
);

-- ─── Triggers to keep FTS5 in sync with entries ───
CREATE TRIGGER IF NOT EXISTS entries_fts_insert
AFTER INSERT ON entries
BEGIN
    INSERT INTO entries_fts (entry_id, title, description, tags_text, personal_notes, details_text)
    VALUES (
        NEW.id,
        NEW.title,
        COALESCE(NEW.description, ''),
        COALESCE((SELECT json_group_array(value) FROM json_each(NEW.tags_json)), ''),
        COALESCE(NEW.personal_notes, ''),
        COALESCE(json_extract(NEW.details_json, '$'), '')
    );
END;

CREATE TRIGGER IF NOT EXISTS entries_fts_update
AFTER UPDATE ON entries
BEGIN
    UPDATE entries_fts
    SET
        title = NEW.title,
        description = COALESCE(NEW.description, ''),
        tags_text = COALESCE((SELECT json_group_array(value) FROM json_each(NEW.tags_json)), ''),
        personal_notes = COALESCE(NEW.personal_notes, ''),
        details_text = COALESCE(json_extract(NEW.details_json, '$'), '')
    WHERE entry_id = NEW.id;
END;

CREATE TRIGGER IF NOT EXISTS entries_fts_delete
AFTER DELETE ON entries
BEGIN
    DELETE FROM entries_fts WHERE entry_id = OLD.id;
END;

-- ─── Default Status Options ───
INSERT OR IGNORE INTO status_options (entity_type, title, sort_order, active) VALUES
    ('entry', 'New', 10, 1),
    ('entry', 'In Progress', 20, 1),
    ('entry', 'Done', 30, 1),
    ('entry', 'Archived', 40, 1),
    ('entry', 'Rejected', 50, 1),
    ('task', 'To Do', 10, 1),
    ('task', 'In Progress', 20, 1),
    ('task', 'Done', 30, 1),
    ('task', 'Cancelled', 40, 1),
    ('task', 'Blocked', 50, 1),
    ('project', 'Active', 10, 1),
    ('project', 'On Hold', 20, 1),
    ('project', 'Completed', 30, 1),
    ('project', 'Archived', 40, 1);

-- ─── Default User Settings ───
INSERT OR IGNORE INTO settings (key, value_json) VALUES
    ('timezone', '{"value": "Europe/Chisinau"}'),
    ('language', '{"value": "ru"}'),
    ('ai_enabled', '{"value": true}'),
    ('reminders_enabled', '{"value": true}');
""",
    2: """
-- ============================================================
-- Migration 2: Capture tables for iPhone Quick Capture
-- ============================================================

-- ─── Devices ───
CREATE TABLE IF NOT EXISTS devices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,      -- SHA256(token)
    token_prefix TEXT NOT NULL,           -- First 8 chars for identification
    is_active BOOLEAN DEFAULT 1 NOT NULL,
    last_sync_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    revoked_at TIMESTAMP
);

CREATE INDEX IF NOT EXISTS ix_devices_user_id ON devices(user_id);
CREATE INDEX IF NOT EXISTS ix_devices_token_hash ON devices(token_hash);
CREATE INDEX IF NOT EXISTS ix_devices_token_prefix ON devices(token_prefix);

-- ─── Captures ───
CREATE TABLE IF NOT EXISTS captures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    uuid TEXT UNIQUE NOT NULL,            -- Client-generated UUID (v4)
    device_id INTEGER REFERENCES devices(id) ON DELETE SET NULL,
    source TEXT NOT NULL,                 -- 'voice' | 'text'
    status TEXT DEFAULT 'pending' NOT NULL,
    original_filename TEXT,
    original_path TEXT,                   -- Relative to CAPTURE_STORAGE_DIR (YYYY/MM/uuid.m4a)
    original_size INTEGER,
    original_sha256 TEXT,                 -- SHA256 hex
    mime_type TEXT,
    duration_seconds REAL,
    text_content TEXT,                    -- For text captures or transcribed audio
    language TEXT,
    retry_count INTEGER DEFAULT 0 NOT NULL,
    error_message TEXT,
    processing_started_at TIMESTAMP,
    processing_completed_at TIMESTAMP,
    captured_at TIMESTAMP NOT NULL,       -- Device timestamp (ISO 8601)
    received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_captures_user_id ON captures(user_id);
CREATE INDEX IF NOT EXISTS ix_captures_uuid ON captures(uuid);
CREATE INDEX IF NOT EXISTS ix_captures_device_id ON captures(device_id);
CREATE INDEX IF NOT EXISTS ix_captures_status ON captures(status);
CREATE INDEX IF NOT EXISTS ix_captures_captured_at ON captures(captured_at);
CREATE INDEX IF NOT EXISTS ix_captures_sha256_status ON captures(original_sha256, status);
CREATE INDEX IF NOT EXISTS ix_captures_device_status ON captures(device_id, status);

-- ─── Capture Entity Links ───
CREATE TABLE IF NOT EXISTS capture_entity_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
    entity_type TEXT NOT NULL,            -- 'entry' | 'task' | 'inbox'
    entity_id INTEGER NOT NULL,
    confidence REAL NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_capture_entity ON capture_entity_links(capture_id, entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_capture_entity_links_entity ON capture_entity_links(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS ix_capture_entity_links_capture_id ON capture_entity_links(capture_id);

-- ─── Capture Processing Runs ───
CREATE TABLE IF NOT EXISTS capture_processing_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    capture_id INTEGER NOT NULL REFERENCES captures(id) ON DELETE CASCADE,
    run_number INTEGER NOT NULL,
    stage TEXT NOT NULL,                  -- 'transcribe', 'extract', 'validate', 'create', 'notify'
    status TEXT NOT NULL,                 -- 'started', 'completed', 'failed'
    input_summary TEXT,
    output_summary TEXT,
    error TEXT,
    duration_ms INTEGER,
    started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL,
    completed_at TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_capture_run ON capture_processing_runs(capture_id, run_number);
CREATE INDEX IF NOT EXISTS ix_capture_runs_capture_id ON capture_processing_runs(capture_id);
CREATE INDEX IF NOT EXISTS ix_capture_runs_status ON capture_processing_runs(status);
""",
    3: """
-- ============================================================
-- Migration 3: Video link processing fields on captures
-- ============================================================

-- ─── Video metadata columns on captures ───
ALTER TABLE captures ADD COLUMN video_url TEXT;
ALTER TABLE captures ADD COLUMN video_platform TEXT;
ALTER TABLE captures ADD COLUMN video_external_id TEXT;
ALTER TABLE captures ADD COLUMN video_title TEXT;
ALTER TABLE captures ADD COLUMN video_duration_seconds INTEGER;
ALTER TABLE captures ADD COLUMN thumbnail_url TEXT;
ALTER TABLE captures ADD COLUMN ai_title TEXT;
ALTER TABLE captures ADD COLUMN ai_summary TEXT;
ALTER TABLE captures ADD COLUMN full_transcript TEXT;
ALTER TABLE captures ADD COLUMN transcript_provider TEXT;

-- ─── Deduplication index on video URL ───
CREATE UNIQUE INDEX IF NOT EXISTS uq_captures_video_url ON captures(video_url) WHERE video_url IS NOT NULL;

-- ─── Index for video source lookups ───
CREATE INDEX IF NOT EXISTS ix_captures_video_platform ON captures(video_platform) WHERE video_platform IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_captures_video_external_id ON captures(video_external_id) WHERE video_external_id IS NOT NULL;
""",
    4: """
-- ============================================================
-- Migration 4: Screen time tracking (PC + iPhone)
-- ============================================================

CREATE TABLE IF NOT EXISTS screen_time (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device TEXT NOT NULL,
    app_name TEXT NOT NULL,
    category TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL DEFAULT 0,
    recorded_at TIMESTAMP NOT NULL,
    date TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_screen_time_user_id ON screen_time(user_id);
CREATE INDEX IF NOT EXISTS ix_screen_time_device ON screen_time(device);
CREATE INDEX IF NOT EXISTS ix_screen_time_category ON screen_time(category);
CREATE INDEX IF NOT EXISTS ix_screen_time_date ON screen_time(date);
CREATE INDEX IF NOT EXISTS ix_screen_time_user_device_date ON screen_time(user_id, device, date);
CREATE INDEX IF NOT EXISTS ix_screen_time_category_date ON screen_time(category, date);
""",
    5: """
CREATE TABLE IF NOT EXISTS workout_sessions (
    id VARCHAR(36) PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMP NOT NULL,
    duration_min INTEGER NOT NULL,
    bodyweight FLOAT NOT NULL,
    sets_json JSON NOT NULL,
    ai_evaluation_json JSON,
    ai_model VARCHAR(128)
);
CREATE INDEX IF NOT EXISTS ix_workout_sessions_user_id ON workout_sessions(user_id);
CREATE INDEX IF NOT EXISTS ix_workout_sessions_created_at ON workout_sessions(created_at);
CREATE INDEX IF NOT EXISTS ix_workout_sessions_user_created ON workout_sessions(user_id, created_at);
""",
    6: """
CREATE TABLE IF NOT EXISTS user_preferences (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    config_json JSON NOT NULL,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);
""",
    7: """
CREATE TABLE IF NOT EXISTS habit_notes (
    id VARCHAR(80) PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    habit_id VARCHAR(64) NOT NULL,
    text TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_habit_notes_user_id ON habit_notes(user_id);
CREATE INDEX IF NOT EXISTS ix_habit_notes_habit_id ON habit_notes(habit_id);
CREATE INDEX IF NOT EXISTS ix_habit_notes_created_at ON habit_notes(created_at);
CREATE INDEX IF NOT EXISTS ix_habit_notes_user_habit_created ON habit_notes(user_id, habit_id, created_at);
""",
    8: """
-- ============================================================
-- Migration 8: Enhanced video metadata + OCR fields on captures
-- ============================================================

-- ─── Enhanced video metadata from yt-dlp ───
ALTER TABLE captures ADD COLUMN video_description TEXT;
ALTER TABLE captures ADD COLUMN video_tags TEXT;
ALTER TABLE captures ADD COLUMN video_comment_count INTEGER;
ALTER TABLE captures ADD COLUMN video_like_count INTEGER;
ALTER TABLE captures ADD COLUMN video_upload_date TEXT;

-- ─── OCR fields ───
ALTER TABLE captures ADD COLUMN video_path TEXT;
ALTER TABLE captures ADD COLUMN ocr_text TEXT;
ALTER TABLE captures ADD COLUMN ocr_frames_processed INTEGER;
ALTER TABLE captures ADD COLUMN ocr_frames_with_text INTEGER;

-- ─── Index for video source lookups ───
CREATE INDEX IF NOT EXISTS ix_captures_video_external_id ON captures(video_external_id) WHERE video_external_id IS NOT NULL;
""",
    9: """
-- ============================================================
-- Migration 9: Screen Time Reports (iPhone Shortcut daily snapshots)
-- ============================================================

CREATE TABLE IF NOT EXISTS screen_time_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_id INTEGER NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
    collected_at TIMESTAMP NOT NULL,
    local_date TEXT NOT NULL,
    reported_total_seconds INTEGER NOT NULL,
    app_duration_sum_seconds INTEGER NOT NULL,
    total_difference_seconds INTEGER NOT NULL,
    has_discrepancy BOOLEAN NOT NULL DEFAULT 0,
    apps_json JSON NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_screen_time_report_device_collected ON screen_time_reports(device_id, collected_at);
CREATE INDEX IF NOT EXISTS ix_screen_time_reports_user_date ON screen_time_reports(user_id, local_date);
CREATE INDEX IF NOT EXISTS ix_screen_time_reports_user_device_date ON screen_time_reports(user_id, device_id, local_date);
""",
    10: """
-- ============================================================
-- Migration 10: Add collected_at_raw column to preserve original timezone
-- ============================================================

ALTER TABLE screen_time_reports ADD COLUMN collected_at_raw TEXT NOT NULL DEFAULT '';
""",
    11: """
-- ============================================================
-- Migration 11: Add device registration fields (type, pending_code, device_name)
-- ============================================================

ALTER TABLE devices ADD COLUMN device_type TEXT NOT NULL DEFAULT 'iphone';
ALTER TABLE devices ADD COLUMN device_name TEXT NOT NULL DEFAULT '';
ALTER TABLE devices ADD COLUMN pending_code TEXT;
ALTER TABLE devices ADD COLUMN code_expires_at TIMESTAMP;

-- Note: fresh DBs have no 'name' column (model uses device_name directly).
-- Existing DBs with 'name' column would need manual migration if any.

CREATE UNIQUE INDEX IF NOT EXISTS uq_devices_pending_code ON devices(pending_code) WHERE pending_code IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_devices_user_type ON devices(user_id, device_type);
""",
}


def _split_sql_statements(sql: str) -> list[str]:
    """
    Split SQL into statements, respecting BEGIN/END blocks and triggers.
    """
    statements = []
    current = []
    in_trigger = False
    paren_depth = 0
    
    for line in sql.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            current.append(line)
            continue
            
        upper = stripped.upper()
        
        # Detect trigger/function start
        if upper.startswith(("CREATE TRIGGER", "CREATE FUNCTION")):
            in_trigger = True
            paren_depth = 0
            
        # Track parentheses for BEGIN/END
        if in_trigger:
            paren_depth += line.count("(") - line.count(")")
            
        current.append(line)
        
        # Check for statement end (semicolon at line end, not inside trigger)
        if stripped.endswith(";") and not in_trigger:
            statements.append("\n".join(current).strip())
            current = []
        elif in_trigger and upper == "END;":
            in_trigger = False
            statements.append("\n".join(current).strip())
            current = []
    
    # Handle any remaining
    if current:
        remaining = "\n".join(current).strip()
        if remaining:
            statements.append(remaining)
            
    return [s for s in statements if s]


async def run_migrations(engine: AsyncEngine) -> int:
    """
    Run pending migrations and return the current schema version.
    Creates schema_migrations table if not exists.
    """
    async with engine.begin() as conn:
        # Create all tables via SQLAlchemy FIRST (tables must exist before triggers)
        await conn.run_sync(Base.metadata.create_all)

        # Ensure migration tracking table exists
        await conn.exec_driver_sql(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """
        )

        # Get current version
        result = await conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations"))
        current_version = result.scalar() or 0

        # Apply pending migrations
        for version in range(current_version + 1, SCHEMA_VERSION + 1):
            if version in MIGRATIONS:
                logger.info("Applying migration %d", version)
                sql = MIGRATIONS[version]
                # Split by semicolon respecting triggers
                statements = _split_sql_statements(sql)
                for stmt in statements:
                    try:
                        await conn.exec_driver_sql(stmt)
                    except OperationalError as exc:
                        # SQLite ALTER TABLE ADD COLUMN has no IF NOT EXISTS;
                        # treat "duplicate column/table" as idempotent no-ops so
                        # migrations work both on fresh DBs (create_all already
                        # created model-defined columns) and existing DBs.
                        msg = str(exc).lower()
                        if "duplicate column" in msg or "duplicate table" in msg:
                            logger.warning(
                                "Migration %d statement skipped (already exists): %s",
                                version,
                                stmt.strip().splitlines()[0][:80],
                            )
                            continue
                        raise

                # Record migration
                await conn.execute(
                    text("INSERT INTO schema_migrations (version, name) VALUES (:v, :n)"),
                    {"v": version, "n": f"migration_{version}"},
                )
                logger.info("Migration %d applied successfully", version)
            else:
                logger.warning("Migration %d not found, skipping", version)

    return SCHEMA_VERSION


async def get_current_version(engine: AsyncEngine) -> int:
    """Get current schema version."""
    async with engine.begin() as conn:
        result = await conn.execute(text("SELECT COALESCE(MAX(version), 0) FROM schema_migrations"))
        return result.scalar() or 0


async def reset_database(engine: AsyncEngine) -> None:
    """Drop all tables and re-run migrations (dev only!)."""
    logger.warning("DROPPING ALL TABLES - DEVELOPMENT ONLY")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.exec_driver_sql("DROP TABLE IF EXISTS schema_migrations")
        await conn.exec_driver_sql("DROP TABLE IF EXISTS entries_fts")
    await run_migrations(engine)