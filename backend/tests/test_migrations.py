"""Alembic migration and SQLite schema checks."""

import os
import sqlite3
import subprocess
import sys

from app.core.config import PROJECT_ROOT


def run_alembic(database: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{database}"}
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(PROJECT_ROOT / "backend/alembic.ini"), *args],
        cwd=PROJECT_ROOT,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def test_initial_migration_creates_all_tables_and_fts(tmp_path):
    database = str(tmp_path / "migration.db")
    run_alembic(database, "upgrade", "head")
    with sqlite3.connect(database) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert {
            "users",
            "devices",
            "entries",
            "entries_fts",
            "tasks",
            "reminders",
            "habits",
            "habit_checkins",
            "habit_notes",
            "exercises",
            "workout_sessions",
            "screen_time_reports",
            "captures",
            "daily_summaries",
            "weekly_reviews",
            "product_offers",
            "action_log",
            "preferences",
            "settings",
            "pending_states",
        } <= tables
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        triggers = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
        }
        assert {"entries_fts_ai", "entries_fts_au", "entries_fts_ad"} <= triggers
        indexes = connection.execute("PRAGMA index_list(devices)").fetchall()
        assert any(
            row[1] == "uq_devices_token_hash" and row[2] == 1 and row[4] == 1 for row in indexes
        )
        assert any(
            row[2] == "habits" and row[3] == "habit_id"
            for row in connection.execute("PRAGMA foreign_key_list(habit_notes)")
        )
        screen_fks = {
            (row[3], row[2], row[4])
            for row in connection.execute("PRAGMA foreign_key_list(screen_time_reports)")
        }
        assert screen_fks == {("user_id", "users", "id"), ("device_id", "devices", "id")}
        reminder_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(reminders)")
        }
        assert {"status", "claimed_at", "sent_at"} <= reminder_columns
    run_alembic(database, "downgrade", "base")
    with sqlite3.connect(database) as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert "entries_fts" not in tables
        assert "entries" not in tables
