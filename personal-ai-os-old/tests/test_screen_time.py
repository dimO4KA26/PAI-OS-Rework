"""Tests for Screen Time Reports API."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime

import httpx
import pytest

# Set required env vars BEFORE importing app modules
os.environ.setdefault("BOT_TOKEN", "12345678:TESTTOKENFORTESTINGONLY")
os.environ.setdefault("OWNER_TELEGRAM_ID", "12345")
os.environ.setdefault("AI_API_KEY", "sk-test-key")

import app.config
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.models import Device, ScreenTimeReport, User
from app.main import app as fastapi_app

TEST_USER_ID = 12345
TEST_TOKEN = "test-screen-time-token-12345"


def make_auth_header(token: str = TEST_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def screen_time_env(tmp_path):
    """Set up test environment with temp DB."""
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH

    settings.DATABASE_PATH = tmp_path / "screen_time_test.db"

    await init_db()

    # Create test user and device
    factory = get_session_factory()
    async with factory() as session:
        from app.db.repositories.users import UserRepository
        user = await UserRepository(session).get_or_create_user(TEST_USER_ID, timezone="Europe/Chisinau")
        user_id = user.id

        token_hash = hashlib.sha256(TEST_TOKEN.encode()).hexdigest()
        device = Device(
            user_id=user_id,
            device_name="Test iPhone",
            device_type="iphone",
            token_hash=token_hash,
            token_prefix=token_hash[:8],
            is_active=True,
        )
        session.add(device)
        await session.commit()
        device_id = device.id

    fastapi_app.dependency_overrides.clear()

    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield {
            "client": client,
            "user_id": user_id,
            "device_id": device_id,
            "token": TEST_TOKEN,
        }

    fastapi_app.dependency_overrides.clear()
    await close_db()
    settings.DATABASE_PATH = original_db


def sample_report(collected_at: str | None = None, date: str | None = None) -> dict:
    """Generate a sample screen time report."""
    if collected_at is None:
        collected_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    if date is None:
        date = datetime.now(UTC).strftime("%Y-%m-%d")

    return {
        "collected_at": collected_at,
        "date": date,
        "total_screen_time_seconds": 3600,
        "apps": [
            {"name": "ChatGPT", "duration_seconds": 1200},
            {"name": "Telegram", "duration_seconds": 1000},
            {"name": "Safari", "duration_seconds": 800},
            {"name": "Shortcuts", "duration_seconds": 600},
        ],
    }


class TestScreenTimeReports:
    """Tests for POST /api/v1/screen-time/reports"""

    async def test_valid_report_upload(self, screen_time_env):
        """Valid report -> 201, stored with calculated fields."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        report = sample_report()
        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 201, resp.text
        data = resp.json()

        assert "id" in data
        assert data["device_id"] == screen_time_env["device_id"]
        assert data["reported_total_seconds"] == 3600
        assert data["app_duration_sum_seconds"] == 3600  # 1200+1000+800+600
        assert data["total_difference_seconds"] == 0
        assert data["has_discrepancy"] is False
        assert len(data["apps"]) == 4

    async def test_report_with_discrepancy(self, screen_time_env):
        """Report where iOS total != sum of apps."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        # iOS reports 4000 but apps sum to 3600
        report = sample_report()
        report["total_screen_time_seconds"] = 4000

        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 201
        data = resp.json()

        assert data["reported_total_seconds"] == 4000
        assert data["app_duration_sum_seconds"] == 3600
        assert data["total_difference_seconds"] == 400
        assert data["has_discrepancy"] is True

    async def test_idempotent_upload(self, screen_time_env):
        """Same device + collected_at -> returns existing, no duplicate."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        collected_at = "2026-12-23T10:00:00+02:00"
        report = sample_report(collected_at=collected_at, date="2026-12-23")

        # First upload
        resp1 = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp1.status_code == 201
        id1 = resp1.json()["id"]

        # Second upload with same collected_at
        resp2 = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp2.status_code == 201
        id2 = resp2.json()["id"]

        assert id1 == id2  # Same ID returned

        # Verify only one record in DB
        factory = get_session_factory()
        async with factory() as session:
            from sqlalchemy import select
            result = await session.execute(
                select(ScreenTimeReport).where(ScreenTimeReport.device_id == screen_time_env["device_id"])
            )
            reports = list(result.scalars().all())
            assert len(reports) == 1

    async def test_invalid_json_missing_fields(self, screen_time_env):
        """Missing required fields -> 422."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        report = {"collected_at": "2026-12-23T10:00:00Z"}  # missing date, total, apps
        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 422

    async def test_invalid_timestamp(self, screen_time_env):
        """Invalid collected_at format -> 422."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        report = sample_report(collected_at="not-a-timestamp")
        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 422

    async def test_negative_duration(self, screen_time_env):
        """Negative app duration -> 422."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        report = sample_report()
        report["apps"][0]["duration_seconds"] = -100
        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 422

    async def test_empty_apps_list(self, screen_time_env):
        """Empty apps list is valid (0 screen time)."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        report = sample_report()
        report["apps"] = []
        report["total_screen_time_seconds"] = 0

        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["app_duration_sum_seconds"] == 0
        assert data["reported_total_seconds"] == 0

    async def test_auth_failure_invalid_token(self, screen_time_env):
        """Invalid token -> 401."""
        client = screen_time_env["client"]

        report = sample_report()
        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header("invalid-token"),
        )
        assert resp.status_code == 401

    async def test_multiple_reports_same_day_different_times(self, screen_time_env):
        """Multiple snapshots per day allowed (different collected_at)."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        # Morning snapshot
        report1 = sample_report(
            collected_at="2026-12-23T08:00:00+02:00",
            date="2026-12-23",
        )
        report1["total_screen_time_seconds"] = 1800
        report1["apps"] = [{"name": "App1", "duration_seconds": 1800}]

        # Evening snapshot
        report2 = sample_report(
            collected_at="2026-12-23T22:00:00+02:00",
            date="2026-12-23",
        )
        report2["total_screen_time_seconds"] = 3600
        report2["apps"] = [
            {"name": "App1", "duration_seconds": 1800},
            {"name": "App2", "duration_seconds": 1800},
        ]

        resp1 = await client.post(
            "/api/v1/screen-time/reports",
            json=report1,
            headers=make_auth_header(token),
        )
        assert resp1.status_code == 201

        resp2 = await client.post(
            "/api/v1/screen-time/reports",
            json=report2,
            headers=make_auth_header(token),
        )
        assert resp2.status_code == 201

        # Both stored
        factory = get_session_factory()
        async with factory() as session:
            from sqlalchemy import select
            result = await session.execute(
                select(ScreenTimeReport).where(ScreenTimeReport.device_id == screen_time_env["device_id"])
            )
            reports = list(result.scalars().all())
            assert len(reports) == 2


class TestScreenTimeDaily:
    """Tests for GET /api/v1/screen-time/reports/daily"""

    async def test_daily_stats_latest_snapshot(self, screen_time_env):
        """Daily stats use latest snapshot per day."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        # Create two snapshots for same day
        report1 = sample_report(
            collected_at="2026-12-23T08:00:00+02:00",
            date="2026-12-23",
        )
        report1["total_screen_time_seconds"] = 1800
        report1["apps"] = [{"name": "MorningApp", "duration_seconds": 1800}]

        report2 = sample_report(
            collected_at="2026-12-23T22:00:00+02:00",
            date="2026-12-23",
        )
        report2["total_screen_time_seconds"] = 3600
        report2["apps"] = [
            {"name": "MorningApp", "duration_seconds": 1800},
            {"name": "EveningApp", "duration_seconds": 1800},
        ]

        await client.post("/api/v1/screen-time/reports", json=report1, headers=make_auth_header(token))
        await client.post("/api/v1/screen-time/reports", json=report2, headers=make_auth_header(token))

        # Get daily stats - should use latest (evening) snapshot
        resp = await client.get(
            "/api/v1/screen-time/reports/daily?days=7",
            headers=make_auth_header(token),
        )
        assert resp.status_code == 200
        data = resp.json()

        assert len(data) == 1
        day = data[0]
        assert day["date"] == "2026-12-23"
        assert day["reported_total_seconds"] == 3600  # Latest snapshot
        assert day["app_duration_sum_seconds"] == 3600
        assert len(day["top_apps"]) == 2


class TestScreenTimeWeekly:
    """Tests for GET /api/v1/screen-time/reports/weekly-comparison"""

    async def test_weekly_comparison(self, screen_time_env):
        """Week-over-week comparison works."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        # This week
        report = sample_report(
            collected_at="2026-12-23T22:00:00+02:00",  # Wednesday
            date="2026-12-23",
        )
        await client.post("/api/v1/screen-time/reports", json=report, headers=make_auth_header(token))

        resp = await client.get(
            "/api/v1/screen-time/reports/weekly-comparison",
            headers=make_auth_header(token),
        )
        assert resp.status_code == 200
        data = resp.json()

        assert "current_week" in data
        assert "previous_week" in data
        assert "change_pct" in data
        assert data["current_week"]["days_with_data"] >= 1


class TestScreenTimeApps:
    """Tests for GET /api/v1/screen-time/reports/apps"""

    async def test_app_breakdown(self, screen_time_env):
        """App breakdown aggregates across days."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        # Day 1
        report1 = sample_report(
            collected_at="2026-12-22T22:00:00+02:00",
            date="2026-12-22",
        )
        report1["apps"] = [
            {"name": "ChatGPT", "duration_seconds": 1200},
            {"name": "Telegram", "duration_seconds": 1000},
        ]
        await client.post("/api/v1/screen-time/reports", json=report1, headers=make_auth_header(token))

        # Day 2
        report2 = sample_report(
            collected_at="2026-12-23T22:00:00+02:00",
            date="2026-12-23",
        )
        report2["apps"] = [
            {"name": "ChatGPT", "duration_seconds": 1800},
            {"name": "Safari", "duration_seconds": 800},
        ]
        await client.post("/api/v1/screen-time/reports", json=report2, headers=make_auth_header(token))

        resp = await client.get(
            "/api/v1/screen-time/reports/apps?days=30",
            headers=make_auth_header(token),
        )
        assert resp.status_code == 200
        data = resp.json()

        # ChatGPT should be top (3000 total)
        assert data[0]["app_name"] == "ChatGPT"
        assert data[0]["total_seconds"] == 3000
        assert data[0]["days_present"] == 2


class TestScreenTimeToday:
    """Tests for GET /api/v1/screen-time/reports/summary/today"""

    async def test_today_summary(self, screen_time_env):
        """Today's summary returns latest snapshot."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        today = datetime.now(UTC).strftime("%Y-%m-%d")
        report = sample_report(
            collected_at=datetime.now(UTC).isoformat(),
            date=today,
        )
        await client.post("/api/v1/screen-time/reports", json=report, headers=make_auth_header(token))

        resp = await client.get(
            "/api/v1/screen-time/reports/summary/today",
            headers=make_auth_header(token),
        )
        assert resp.status_code == 200
        data = resp.json()

        assert data["date"] == today
        assert data["reported_total_seconds"] == 3600


class TestScreenTimeList:
    """Tests for GET /api/v1/screen-time/reports (list)"""

    async def test_list_reports(self, screen_time_env):
        """List reports with pagination."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        for i in range(3):
            report = sample_report(
                collected_at=f"2026-12-2{i+1}T22:00:00+02:00",
                date=f"2026-12-2{i+1}",
            )
            await client.post("/api/v1/screen-time/reports", json=report, headers=make_auth_header(token))

        resp = await client.get(
            "/api/v1/screen-time/reports?limit=2",
            headers=make_auth_header(token),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2

        # Check ordering (newest first)
        assert data[0]["local_date"] >= data[1]["local_date"]


class TestScreenTimeGetById:
    """Tests for GET /api/v1/screen-time/reports/{id}"""

    async def test_get_report_by_id(self, screen_time_env):
        """Get specific report by ID."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        report = sample_report()
        create_resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        report_id = create_resp.json()["id"]

        resp = await client.get(
            f"/api/v1/screen-time/reports/{report_id}",
            headers=make_auth_header(token),
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == report_id

    async def test_get_report_not_found(self, screen_time_env):
        """Non-existent report -> 404."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        resp = await client.get(
            "/api/v1/screen-time/reports/99999",
            headers=make_auth_header(token),
        )
        assert resp.status_code == 404


class TestScreenTimeCalculations:
    """Tests for calculation correctness."""

    async def test_reported_total_preserved(self, screen_time_env):
        """Server preserves reported total exactly."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        report = sample_report()
        report["total_screen_time_seconds"] = 9999  # Arbitrary value
        report["apps"] = [{"name": "Test", "duration_seconds": 100}]

        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 201
        data = resp.json()

        assert data["reported_total_seconds"] == 9999
        assert data["app_duration_sum_seconds"] == 100
        assert data["total_difference_seconds"] == 9899

    async def test_timezone_handling(self, screen_time_env):
        """Timezone in collected_at is preserved."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        # Timestamp with explicit timezone offset
        report = sample_report(
            collected_at="2026-12-23T09:02:00+02:00",  # EET
            date="2026-12-23",
        )
        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 201
        data = resp.json()

        # collected_at should preserve the timezone
        assert "+02:00" in data["collected_at"] or "Z" in data["collected_at"]

    async def test_local_date_from_shortcut_used(self, screen_time_env):
        """The date field from Shortcut is used as local_date."""
        client = screen_time_env["client"]
        token = screen_time_env["token"]

        # collected_at is late evening UTC but date says next day locally
        report = sample_report(
            collected_at="2026-12-23T22:00:00+02:00",  # 20:00 UTC
            date="2026-12-24",  # But locally it's already the 24th
        )
        resp = await client.post(
            "/api/v1/screen-time/reports",
            json=report,
            headers=make_auth_header(token),
        )
        assert resp.status_code == 201
        data = resp.json()

        assert data["local_date"] == "2026-12-24"