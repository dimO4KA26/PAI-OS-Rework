"""Screen Time API: intake with discrepancy, route order, dates, isolation."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.core.time import local_today
from app.db import ScreenTimeReport, session_scope
from app.db.repositories import DeviceRepository, UserRepository
from app.main import create_app

TZ = ZoneInfo("Europe/Chisinau")

# Real user payload: reported total 4091 vs 11 apps summing to 4279.
IPHONE_PAYLOAD = {
    "collected_at": "2026-12-23T08:52:08+02:00",
    "date": "2026-12-23",
    "total_screen_time_seconds": 4091,
    "apps": [
        {"name": "ChatGPT", "duration_seconds": 1035},
        {"name": "Telegram", "duration_seconds": 620},
        {"name": "Safari", "duration_seconds": 540},
        {"name": "YouTube", "duration_seconds": 430},
        {"name": "Instagram", "duration_seconds": 380},
        {"name": "Notes", "duration_seconds": 300},
        {"name": "WhatsApp", "duration_seconds": 260},
        {"name": "Google Maps", "duration_seconds": 240},
        {"name": "Reddit", "duration_seconds": 180},
        {"name": "Spotify", "duration_seconds": 150},
        {"name": "Calculator", "duration_seconds": 144},
    ],
}


def make_app(database):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=123)
    return create_app(settings, database)


def owner_headers(sign_init_data):
    return {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}


async def register_device(client, headers, *, name, platform=None):
    body = {"name": name}
    if platform is not None:
        body["platform"] = platform
    response = await client.post("/api/v1/devices", json=body, headers=headers)
    assert response.status_code == 201
    return response.json()


def local_iso(hour: int, minute: int = 0, day=None) -> str:
    day = day or local_today()
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ).isoformat()


async def seed_report(
    database,
    user_id,
    *,
    local_date,
    collected_at,
    reported,
    apps=(),
    device_id=None,
    platform=None,
    computed=None,
    discrepancy=None,
):
    durations = [int(app["duration_seconds"]) for app in apps]
    computed = sum(durations) if computed is None else computed
    discrepancy = reported - computed if discrepancy is None else discrepancy
    async with session_scope(database) as session:
        report = ScreenTimeReport(
            user_id=user_id,
            device_id=device_id,
            platform=platform,
            collected_at=collected_at,
            local_date=local_date,
            reported_total_seconds=reported,
            computed_apps_total_seconds=computed,
            discrepancy_seconds=discrepancy,
            apps=[dict(app) for app in apps],
        )
        session.add(report)
        await session.flush()
        return report.id


@pytest.mark.asyncio
async def test_post_real_iphone_payload_saves_discrepancy(database, sign_init_data):
    assert len(IPHONE_PAYLOAD["apps"]) == 11
    assert sum(a["duration_seconds"] for a in IPHONE_PAYLOAD["apps"]) == 4279

    app = make_app(database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = owner_headers(sign_init_data)
        iphone = await register_device(client, headers, name="iPhone", platform="ios")
        response = await client.post(
            "/api/v1/screen-time/reports",
            json=IPHONE_PAYLOAD,
            headers={"Authorization": f"Bearer {iphone['token']}"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["reported_total_seconds"] == 4091
        assert body["computed_apps_total_seconds"] == 4279
        assert body["discrepancy_seconds"] == -188  # accepted, not rejected
        assert body["device_id"] == iphone["id"]
        assert body["platform"] == "ios"
        assert body["local_date"] == "2026-12-23"
        assert len(body["apps"]) == 11
        assert body["apps"][0] == {
            "name": "ChatGPT",
            "duration_seconds": 1035,
            "category": "ai",
        }

        # Owner can read the report back by id.
        own = await client.get(
            f"/api/v1/screen-time/reports/{body['id']}", headers=headers
        )
        assert own.status_code == 200
        assert own.json()["discrepancy_seconds"] == -188

        # Platform comes from the request when the device has none.
        windows = await register_device(client, headers, name="PC")
        win_payload = {**IPHONE_PAYLOAD, "platform": "windows"}
        win = await client.post(
            "/api/v1/screen-time/reports",
            json=win_payload,
            headers={"Authorization": f"Bearer {windows['token']}"},
        )
        assert win.status_code == 201
        assert win.json()["platform"] == "windows"
        assert win.json()["device_id"] == windows["id"]

    async with session_scope(database) as session:
        rows = list((await session.scalars(select(ScreenTimeReport))).all())
        assert len(rows) == 2
        iphone_row = next(r for r in rows if r.platform == "ios")
        assert iphone_row.reported_total_seconds == 4091
        assert iphone_row.computed_apps_total_seconds == 4279
        assert iphone_row.discrepancy_seconds == -188
        assert iphone_row.device_id is not None
        assert iphone_row.apps[0]["name"] == "ChatGPT"


@pytest.mark.asyncio
async def test_static_routes_registered_before_report_id(database, sign_init_data):
    app = make_app(database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = owner_headers(sign_init_data)
        iphone = await register_device(client, headers, name="iPhone", platform="ios")
        created = await client.post(
            "/api/v1/screen-time/reports",
            json=IPHONE_PAYLOAD,
            headers={"Authorization": f"Bearer {iphone['token']}"},
        )
        assert created.status_code == 201

        paths = [
            "/api/v1/screen-time/reports/combined",
            "/api/v1/screen-time/reports/combined?date=2026-12-23",
            "/api/v1/screen-time/reports/summary/today",
            "/api/v1/screen-time/reports/daily",
            "/api/v1/screen-time/reports/apps",
            "/api/v1/screen-time/reports/weekly-comparison",
        ]
        for path in paths:
            response = await client.get(path, headers=headers)
            assert response.status_code == 200, f"{path} -> {response.status_code}"

        # The parameterized route still works for a real id.
        report_id = created.json()["id"]
        single = await client.get(
            f"/api/v1/screen-time/reports/{report_id}", headers=headers
        )
        assert single.status_code == 200


@pytest.mark.asyncio
async def test_daily_end_date_is_inclusive(database, sign_init_data):
    app = make_app(database)
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        owner_id = owner.id
    await seed_report(
        database,
        owner_id,
        local_date=date(2026, 12, 20),
        collected_at=datetime(2026, 12, 20, 9, 0, tzinfo=TZ),
        reported=3600,
        platform="ios",
        apps=[{"name": "Safari", "duration_seconds": 3600}],
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = owner_headers(sign_init_data)
        base = "/api/v1/screen-time/reports/daily"

        # Report on the very end_date MUST be returned.
        response = await client.get(
            f"{base}?start_date=2026-12-20&end_date=2026-12-20", headers=headers
        )
        assert response.status_code == 200
        days = response.json()["days"]
        assert [day["date"] for day in days] == ["2026-12-20"]
        assert days[0]["total_seconds"] == 3600

        # Strictly outside the range -> nothing.
        response = await client.get(
            f"{base}?start_date=2026-12-18&end_date=2026-12-19", headers=headers
        )
        assert response.status_code == 200
        assert response.json()["days"] == []

        # Report on the start_date is included too (>= and <=).
        response = await client.get(
            f"{base}?start_date=2026-12-20&end_date=2026-12-27", headers=headers
        )
        assert response.status_code == 200
        assert [day["date"] for day in response.json()["days"]] == ["2026-12-20"]

        # Inverted range is rejected explicitly.
        response = await client.get(
            f"{base}?start_date=2026-12-21&end_date=2026-12-20", headers=headers
        )
        assert response.status_code == 422


@pytest.mark.asyncio
async def test_freshest_snapshot_per_device_no_double_count(database, sign_init_data):
    today = local_today()
    app = make_app(database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = owner_headers(sign_init_data)
        iphone = await register_device(client, headers, name="iPhone", platform="ios")
        windows = await register_device(client, headers, name="PC", platform="windows")
        iphone_headers = {"Authorization": f"Bearer {iphone['token']}"}
        windows_headers = {"Authorization": f"Bearer {windows['token']}"}

        def payload(total, apps, hour, minute=0):
            return {
                "collected_at": local_iso(hour, minute),
                "date": today.isoformat(),
                "total_screen_time_seconds": total,
                "apps": apps,
            }

        # Three iPhone snapshots: the freshest (same collected_at, higher id) wins.
        old = await client.post(
            "/api/v1/screen-time/reports",
            json=payload(
                1000, [{"name": "ChatGPT", "duration_seconds": 9999}], 6
            ),
            headers=iphone_headers,
        )
        mid = await client.post(
            "/api/v1/screen-time/reports",
            json=payload(2500, [{"name": "ChatGPT", "duration_seconds": 2500}], 7),
            headers=iphone_headers,
        )
        fresh = await client.post(
            "/api/v1/screen-time/reports",
            json=payload(
                3000,
                [
                    {"name": "ChatGPT", "duration_seconds": 2000},
                    {"name": "Telegram", "duration_seconds": 1000},
                ],
                7,
            ),
            headers=iphone_headers,
        )
        assert old.status_code == mid.status_code == fresh.status_code == 201

        # One Windows snapshot the same day.
        win = await client.post(
            "/api/v1/screen-time/reports",
            json=payload(
                2000,
                [
                    {"name": "Code", "duration_seconds": 1200},
                    {"name": "ChatGPT", "duration_seconds": 800},
                ],
                6,
                30,
            ),
            headers=windows_headers,
        )
        assert win.status_code == 201

        # summary/today: freshest iPhone 3000 + Windows 2000, no double count.
        today_summary = await client.get(
            "/api/v1/screen-time/reports/summary/today", headers=headers
        )
        assert today_summary.status_code == 200
        body = today_summary.json()
        assert body["date"] == today.isoformat()
        assert body["total_seconds"] == 5000
        assert body["reports_count"] == 2
        assert {d["device_name"] for d in body["devices"]} == {"iPhone", "PC"}

        # combined: общий итог, разбивка по устройствам, объединённый топ.
        combined = await client.get(
            f"/api/v1/screen-time/reports/combined?date={today.isoformat()}",
            headers=headers,
        )
        assert combined.status_code == 200
        combined_body = combined.json()
        assert combined_body["total_seconds"] == 5000
        assert len(combined_body["devices"]) == 2
        # The stale 9999 ChatGPT snapshot must not leak into the top list.
        assert combined_body["top_apps"] == [
            {"name": "ChatGPT", "duration_seconds": 2800, "category": "ai"},
            {"name": "Code", "duration_seconds": 1200, "category": "work"},
            {"name": "Telegram", "duration_seconds": 1000, "category": "communication"},
        ]

        # apps: same freshest-snapshot rule, no double counting.
        apps = await client.get(
            "/api/v1/screen-time/reports/apps"
            f"?start_date={today.isoformat()}&end_date={today.isoformat()}",
            headers=headers,
        )
        assert apps.status_code == 200
        assert apps.json()["apps"] == combined_body["top_apps"]


@pytest.mark.asyncio
async def test_apps_aggregate_freshest_per_day_and_device(database, sign_init_data):
    today = local_today()
    yesterday = today.fromordinal(today.toordinal() - 1)
    app = make_app(database)
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        owner_id = owner.id

    # Yesterday: two iPhone snapshots (freshest wins) + one Windows snapshot.
    await seed_report(
        database,
        owner_id,
        local_date=yesterday,
        collected_at=datetime(yesterday.year, yesterday.month, yesterday.day, 6, 0, tzinfo=TZ),
        reported=1000,
        platform="ios",
        apps=[{"name": "ChatGPT", "duration_seconds": 9999}],
    )
    await seed_report(
        database,
        owner_id,
        local_date=yesterday,
        collected_at=datetime(yesterday.year, yesterday.month, yesterday.day, 20, 0, tzinfo=TZ),
        reported=1500,
        platform="ios",
        apps=[{"name": "ChatGPT", "duration_seconds": 1500}],
    )
    await seed_report(
        database,
        owner_id,
        local_date=yesterday,
        collected_at=datetime(yesterday.year, yesterday.month, yesterday.day, 7, 0, tzinfo=TZ),
        reported=400,
        platform="windows",
        apps=[{"name": "Code", "duration_seconds": 400}],
    )
    # Today: one iPhone snapshot.
    await seed_report(
        database,
        owner_id,
        local_date=today,
        collected_at=datetime(today.year, today.month, today.day, 9, 0, tzinfo=TZ),
        reported=500,
        platform="ios",
        apps=[{"name": "ChatGPT", "duration_seconds": 500}],
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = owner_headers(sign_init_data)
        response = await client.get(
            "/api/v1/screen-time/reports/apps"
            f"?start_date={yesterday.isoformat()}&end_date={today.isoformat()}",
            headers=headers,
        )
        assert response.status_code == 200
        # Yesterday iPhone freshest = 1500 (9999 is superseded), plus today 500.
        assert response.json()["apps"] == [
            {"name": "ChatGPT", "duration_seconds": 2000, "category": "ai"},
            {"name": "Code", "duration_seconds": 400, "category": "work"},
        ]


@pytest.mark.asyncio
async def test_auth_required_and_user_isolation(database, sign_init_data):
    app = make_app(database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        headers = owner_headers(sign_init_data)
        iphone = await register_device(client, headers, name="iPhone", platform="ios")
        token = iphone["token"]
        bearer = {"Authorization": f"Bearer {token}"}

        # No device token at all -> 401.
        assert (
            await client.post(
                "/api/v1/screen-time/reports", json=IPHONE_PAYLOAD
            )
        ).status_code == 401
        # Wrong bearer token -> 401.
        assert (
            await client.post(
                "/api/v1/screen-time/reports",
                json=IPHONE_PAYLOAD,
                headers={"Authorization": "Bearer wrong-token"},
            )
        ).status_code == 401
        # Owner init data is NOT a device token -> 401.
        assert (
            await client.post(
                "/api/v1/screen-time/reports", json=IPHONE_PAYLOAD, headers=headers
            )
        ).status_code == 401

        created = await client.post(
            "/api/v1/screen-time/reports", json=IPHONE_PAYLOAD, headers=bearer
        )
        assert created.status_code == 201
        report_id = created.json()["id"]

        # Reads demand owner auth.
        assert (
            await client.get(f"/api/v1/screen-time/reports/{report_id}")
        ).status_code == 401
        assert (
            await client.get("/api/v1/screen-time/reports/summary/today")
        ).status_code == 401

        # Another Telegram user is not the owner -> 403.
        other_headers = {
            "X-Telegram-Init-Data": sign_init_data("bot-token", 456, username="other")
        }
        assert (
            await client.get(
                f"/api/v1/screen-time/reports/{report_id}", headers=other_headers
            )
        ).status_code == 403

        # A device registered by another user -> 403.
        async with session_scope(database) as session:
            other = await UserRepository(session).get_or_create(456)
            repository = DeviceRepository(session)
            foreign_device = await repository.register(other.id, "Foreign iPhone", "ios")
            foreign_token = await repository.issue_token(foreign_device)
        assert (
            await client.post(
                "/api/v1/screen-time/reports",
                json=IPHONE_PAYLOAD,
                headers={"Authorization": f"Bearer {foreign_token}"},
            )
        ).status_code == 403

        # Foreign report -> 404 (no existence leak), unknown id -> 404.
        async with session_scope(database) as session:
            other = await UserRepository(session).get_or_create(456)
            other_id = other.id
        foreign_report = await seed_report(
            database,
            other_id,
            local_date=date(2026, 12, 23),
            collected_at=datetime(2026, 12, 23, 9, 0, tzinfo=TZ),
            reported=100,
            platform="ios",
        )
        assert (
            await client.get(
                f"/api/v1/screen-time/reports/{foreign_report}", headers=headers
            )
        ).status_code == 404
        assert (
            await client.get("/api/v1/screen-time/reports/999999", headers=headers)
        ).status_code == 404

        # The owner still sees exactly one own report.
        daily = await client.get("/api/v1/screen-time/reports/daily", headers=headers)
        assert daily.status_code == 200
        assert sum(len(day["devices"]) for day in daily.json()["days"]) == 1


@pytest.mark.asyncio
async def test_weekly_comparison_current_vs_previous(database, sign_init_data):
    today = local_today()
    current_start = today - timedelta(days=today.weekday())
    previous_start = current_start - timedelta(days=7)
    previous_end = current_start - timedelta(days=1)

    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        owner_id = owner.id

    def at(day, hour):
        return datetime(day.year, day.month, day.day, hour, 0, tzinfo=TZ)

    # Previous week: two freshest snapshots on the first day (9999 superseded).
    await seed_report(
        database,
        owner_id,
        local_date=previous_start,
        collected_at=at(previous_start, 6),
        reported=9999,
        platform="windows",
        apps=[{"name": "Code", "duration_seconds": 9999}],
    )
    await seed_report(
        database,
        owner_id,
        local_date=previous_start,
        collected_at=at(previous_start, 20),
        reported=1000,
        platform="windows",
        apps=[{"name": "Code", "duration_seconds": 1000}],
    )
    await seed_report(
        database,
        owner_id,
        local_date=previous_start + timedelta(days=2),
        collected_at=at(previous_start + timedelta(days=2), 12),
        reported=2000,
        platform="ios",
    )
    # Last day of the previous week (its end boundary) is included.
    await seed_report(
        database,
        owner_id,
        local_date=previous_end,
        collected_at=at(previous_end, 21),
        reported=500,
        platform="ios",
    )
    # Two weeks ago: must NOT count.
    await seed_report(
        database,
        owner_id,
        local_date=previous_start - timedelta(days=7),
        collected_at=at(previous_start - timedelta(days=7), 10),
        reported=55555,
        platform="ios",
    )
    # Current week.
    await seed_report(
        database,
        owner_id,
        local_date=current_start,
        collected_at=at(current_start, 8),
        reported=800,
        platform="ios",
    )
    await seed_report(
        database,
        owner_id,
        local_date=today,
        collected_at=at(today, 10),
        reported=1200,
        platform="ios",
    )

    app = make_app(database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/api/v1/screen-time/reports/weekly-comparison",
            headers=owner_headers(sign_init_data),
        )
        assert response.status_code == 200
        body = response.json()

    expected_previous = 1000 + 2000 + 500
    if current_start == today:
        # Monday: both current-week snapshots land on the same day/device key.
        expected_current = 1200
        current_days = 1
    else:
        expected_current = 800 + 1200
        current_days = 2
    assert body["current"]["start_date"] == current_start.isoformat()
    assert body["current"]["end_date"] == today.isoformat()
    assert body["current"]["total_seconds"] == expected_current
    assert body["previous"]["start_date"] == previous_start.isoformat()
    assert body["previous"]["end_date"] == previous_end.isoformat()
    assert body["previous"]["total_seconds"] == expected_previous
    assert body["delta_seconds"] == expected_current - expected_previous
    assert body["delta_percent"] == round(
        (expected_current - expected_previous) * 100 / expected_previous, 1
    )
    assert body["previous"]["days"] == 3
    assert body["current"]["days"] == current_days


@pytest.mark.asyncio
async def test_apps_list_is_capped_at_200_entries(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        device = await register_device(client, headers, name="iPhone", platform="ios")
        bearer = {"Authorization": f"Bearer {device['token']}"}

        def payload(apps_count: int):
            return {
                "collected_at": IPHONE_PAYLOAD["collected_at"],
                "date": IPHONE_PAYLOAD["date"],
                "total_screen_time_seconds": apps_count,
                "apps": [
                    {"name": f"App{i}", "duration_seconds": 1} for i in range(apps_count)
                ],
                "platform": "ios",
            }

        accepted = await client.post(
            "/api/v1/screen-time/reports", json=payload(200), headers=bearer
        )
        assert accepted.status_code == 201, accepted.text
        rejected = await client.post(
            "/api/v1/screen-time/reports", json=payload(201), headers=bearer
        )
        assert rejected.status_code == 422
