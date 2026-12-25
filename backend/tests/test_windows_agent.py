"""Windows agent: idle-aware aggregation, offline queue and payload format."""

import urllib.error
import urllib.request
from datetime import UTC, date, datetime, timedelta, timezone

import httpx
import pytest
import screen_time_agent as agent
from agent_logic import (
    OfflineQueue,
    build_payload,
    load_env,
    load_state,
    new_state,
    record_sample,
    roll_day,
    save_state,
    screen_seconds,
)
from screen_time_agent import (
    clamp_elapsed,
    elapsed_since,
    unsigned_idle_seconds,
)

from app.core.config import Settings
from app.main import create_app

TZ_PLUS_2 = timezone(timedelta(hours=2))
MOMENT = datetime(2026, 12, 23, 8, 52, 8, tzinfo=TZ_PLUS_2)


def test_screen_seconds_idle_handling():
    # Small idle gap is subtracted.
    assert screen_seconds(60, 5, idle_threshold_seconds=90) == 55
    # Idle at or above the threshold kills the whole interval.
    assert screen_seconds(60, 90, idle_threshold_seconds=90) == 0
    assert screen_seconds(60, 600, idle_threshold_seconds=90) == 0
    # Degenerate inputs never go negative.
    assert screen_seconds(0, 0) == 0
    assert screen_seconds(-5, 0) == 0
    assert screen_seconds(60, -1) == 60
    assert screen_seconds(60, 120) == 0


def test_record_sample_and_roll_day(tmp_path):
    state = new_state(date(2026, 12, 23))
    record_sample(state["apps"], "ChatGPT", 100)
    record_sample(state["apps"], "  Code  ", 50)
    record_sample(state["apps"], "Ignored", 0)  # zero seconds: skipped
    record_sample(state["apps"], None, 30)  # empty name -> Unknown
    assert state["apps"] == {"ChatGPT": 100, "Code": 50, "Unknown": 30}

    path = tmp_path / "state.json"
    save_state(path, state)
    loaded = load_state(path)
    assert loaded == state
    # Same day keeps the accumulator, a new day starts clean.
    assert roll_day(loaded, date(2026, 12, 23)) is loaded
    assert roll_day(loaded, date(2026, 12, 24)) == {
        "date": "2026-12-24",
        "apps": {},
    }
    assert roll_day(None, date(2026, 12, 23)) == new_state(date(2026, 12, 23))
    # A corrupt state file is treated as "no state", not as a crash.
    path.write_text("{broken", encoding="utf-8")
    assert load_state(path) is None
    assert roll_day(load_state(path), date(2026, 12, 23)) == new_state(
        date(2026, 12, 23)
    )


def test_build_payload_matches_iphone_format():
    payload = build_payload(
        {"Telegram": 620, "ChatGPT": 1035}, collected_at=MOMENT, local_date=MOMENT.date()
    )
    assert payload == {
        "collected_at": "2026-12-23T08:52:08+02:00",
        "date": "2026-12-23",
        "total_screen_time_seconds": 1655,
        "apps": [
            {"name": "ChatGPT", "duration_seconds": 1035},
            {"name": "Telegram", "duration_seconds": 620},
        ],
    }
    empty = build_payload({}, collected_at=MOMENT, local_date=date(2026, 12, 23))
    assert empty["total_screen_time_seconds"] == 0
    assert empty["apps"] == []


def test_offline_queue_persistence_cap_and_corrupt_file(tmp_path):
    path = tmp_path / "queue.json"
    queue = OfflineQueue(path, max_items=2)
    for index in range(3):
        assert queue.append({"n": index}) <= 2
    # Cap keeps the newest reports only.
    assert [item["n"] for item in queue.load()] == [1, 2]
    # A second process sees the same queue.
    assert [item["n"] for item in OfflineQueue(path).load()] == [1, 2]

    OfflineQueue(path).replace([{"n": 9}])
    assert OfflineQueue(path).load() == [{"n": 9}]
    OfflineQueue(path).clear()
    assert OfflineQueue(path).load() == []

    # Corrupt queue file: start empty instead of crashing, then append works.
    path.write_text("{broken json", encoding="utf-8")
    broken = OfflineQueue(path)
    assert broken.load() == []
    broken.append({"n": 7})
    assert broken.load() == [{"n": 7}]


def test_load_env_parsing(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "# comment\n"
        "\n"
        "export API_BASE_URL=\"https://example.com\"\n"
        "DEVICE_TOKEN='secret-token'\n"
        "SYNC_INTERVAL_SECONDS=120\n"
        "NO_SEPARATOR_LINE\n"
        "EMPTY_VALUE=\n",
        encoding="utf-8",
    )
    values = load_env(env_path)
    assert values == {
        "API_BASE_URL": "https://example.com",
        "DEVICE_TOKEN": "secret-token",
        "SYNC_INTERVAL_SECONDS": "120",
        "EMPTY_VALUE": "",
    }
    assert load_env(tmp_path / "missing.env") == {}


def test_flush_queue_stops_on_first_failure(tmp_path, monkeypatch):
    queue = OfflineQueue(tmp_path / "queue.json")
    for index in (1, 2, 3):
        queue.append({"n": index})
    sent: list[int] = []

    def fake_send(api_base, token, payload, *, timeout=20, allow_insecure_http=False):
        sent.append(payload["n"])
        return payload["n"] == 1  # first upload works, second fails

    monkeypatch.setattr(agent, "send_report", fake_send)
    assert agent.flush_queue("https://example.com", "token", queue) is False
    assert sent == [1, 2]  # stopped at the first failure
    assert [item["n"] for item in queue.load()] == [2, 3]

    monkeypatch.setattr(agent, "send_report", lambda *args, **kwargs: True)
    assert agent.flush_queue("https://example.com", "token", queue) is True
    assert len(queue) == 0


def test_sync_report_queues_offline_then_replays(tmp_path, monkeypatch):
    queue = OfflineQueue(tmp_path / "queue.json")

    monkeypatch.setattr(agent, "send_report", lambda *args, **kwargs: False)
    assert agent.sync_report("https://example.com", "token", queue, {"n": 9}) is False
    assert [item["n"] for item in queue.load()] == [9]

    order: list[int] = []

    def back_online(api_base, token, payload, *, timeout=20, allow_insecure_http=False):
        order.append(payload["n"])
        return True

    monkeypatch.setattr(agent, "send_report", back_online)
    assert agent.sync_report("https://example.com", "token", queue, {"n": 10}) is True
    assert order == [9, 10]  # queued report is replayed before the new one
    assert len(queue) == 0


@pytest.mark.asyncio
async def test_agent_payload_accepted_by_api(database, sign_init_data):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=123)
    app = create_app(settings, database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        owner = {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}
        registered = await client.post(
            "/api/v1/devices",
            json={"name": "PC", "platform": "windows"},
            headers=owner,
        )
        assert registered.status_code == 201

        payload = build_payload(
            {"ChatGPT": 100, "Code": 50},
            collected_at=MOMENT,
            local_date=date(2026, 12, 23),
        )
        assert payload["total_screen_time_seconds"] == 150
        # A reported total different from the apps sum must still be accepted.
        payload["total_screen_time_seconds"] = 200
        response = await client.post(
            "/api/v1/screen-time/reports",
            json=payload,
            headers={"Authorization": f"Bearer {registered.json()['token']}"},
        )
        assert response.status_code == 201
        body = response.json()
        assert body["reported_total_seconds"] == 200
        assert body["computed_apps_total_seconds"] == 150
        assert body["discrepancy_seconds"] == 50
        assert body["platform"] == "windows"
        assert body["local_date"] == "2026-12-23"


def test_clamp_elapsed_caps_sleep_and_pause():
    # A healthy gap passes through untouched.
    assert clamp_elapsed(30, 30) == 30
    assert clamp_elapsed(45, 30) == 45
    assert clamp_elapsed(59, 30) == 59
    # Laptop sleep (8 hours) is capped at two sample intervals.
    assert clamp_elapsed(8 * 3600, 30) == 60
    assert clamp_elapsed(61, 30) == 60
    # Never negative.
    assert clamp_elapsed(0, 30) == 0
    assert clamp_elapsed(-5, 30) == 0


def test_unsigned_idle_seconds_handles_32bit_wrap():
    # Normal case: plain difference in seconds.
    assert unsigned_idle_seconds(10_000, 4_000) == 6
    assert unsigned_idle_seconds(5_000, 5_000) == 0
    # Tick counter wrapped past 2^32 (~49.7 days of uptime): still correct.
    assert unsigned_idle_seconds(0x000003E8, 0xFFFFFC18) == 2
    assert unsigned_idle_seconds(0x00000005, 0xFFFFFFF0) == 0
    # A signed reading of GetTickCount (negative Python int) is also fine.
    assert unsigned_idle_seconds(-1, 0xFFFFFFF0) == 0


def test_elapsed_since_uses_previous_stamp():
    moment = datetime(2026, 12, 23, 8, 0, 0, tzinfo=UTC)
    # Missing or malformed stamp falls back to the sample interval.
    assert elapsed_since(None, moment, fallback=30) == 30
    assert elapsed_since("not-a-date", moment, fallback=30) == 30
    assert (
        elapsed_since((moment - timedelta(seconds=45)).isoformat(), moment, fallback=30)
        == 45
    )
    # A stamp from the future never produces a negative elapsed.
    assert (
        elapsed_since((moment + timedelta(seconds=10)).isoformat(), moment, fallback=30)
        == 0
    )


def test_sample_tick_clamps_sleep_gap(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "collect_windows_sample", lambda: ("TestApp", 5))
    config = {
        "STATE_FILE": str(tmp_path / "state.json"),
        "QUEUE_FILE": str(tmp_path / "queue.json"),
        "SAMPLE_INTERVAL_SECONDS": "30",
        "_DRY_RUN": "1",
    }
    first = datetime(2026, 12, 23, 8, 0, 0, tzinfo=TZ_PLUS_2)

    # First sample of the day: no previous stamp -> one sample interval,
    # minus the 5 second idle gap.
    first_payload = agent.sample_tick(config, now=first)
    assert first_payload["total_screen_time_seconds"] == 30 - 5

    # The laptop sleeps 8 hours: only two sample intervals are credited.
    second = first + timedelta(hours=8)
    second_payload = agent.sample_tick(config, now=second)
    assert second_payload["total_screen_time_seconds"] == (30 - 5) + (60 - 5)
    assert second_payload["apps"] == [{"name": "TestApp", "duration_seconds": 80}]


# ---------------------------------------------------------------------------
# API base URL policy and redirect handling (token must never leak).
# ---------------------------------------------------------------------------
def test_validate_api_base_url_accepts_https_only_by_default():
    validate = agent.validate_api_base_url
    assert validate("https://api.example.com") == "https://api.example.com"
    assert validate("https://api.example.com/") == "https://api.example.com"
    assert validate("https://api.example.com:8443/v1") == "https://api.example.com:8443/v1"
    assert validate("  https://api.example.com  ") == "https://api.example.com"
    for bad in (
        "",
        "   ",
        "api.example.com",
        "ftp://api.example.com",
        "http://api.example.com",
        "http://localhost:8000",  # loopback HTTP still needs the explicit flag
        "http://127.0.0.1:8000",
        "https://user:pass@api.example.com",
        "https://user@api.example.com",
        "https://api.example.com:99999",
        "https://exa mple.com",
        "https://",
    ):
        with pytest.raises(ValueError):
            validate(bad)


def test_validate_api_base_url_loopback_http_requires_explicit_flag():
    validate = agent.validate_api_base_url
    assert validate("http://localhost:8000", allow_insecure_http=True) == "http://localhost:8000"
    assert validate("http://127.0.0.1:8000/", allow_insecure_http=True) == "http://127.0.0.1:8000"
    assert validate("http://[::1]:8000", allow_insecure_http=True) == "http://[::1]:8000"
    # The flag never legitimises plain HTTP to a real host.
    with pytest.raises(ValueError):
        validate("http://api.example.com", allow_insecure_http=True)
    with pytest.raises(ValueError):
        validate("http://localhost:8000.evil.example.com", allow_insecure_http=True)


def test_env_allows_insecure_http_only_for_explicit_truthy_values():
    flag = agent.env_allows_insecure_http
    assert flag({"ALLOW_INSECURE_HTTP": "1"}) is True
    assert flag({"ALLOW_INSECURE_HTTP": "true"}) is True
    assert flag({"ALLOW_INSECURE_HTTP": " TRUE "}) is True
    assert flag({"ALLOW_INSECURE_HTTP": "yes"}) is True
    assert flag({"ALLOW_INSECURE_HTTP": "on"}) is True
    assert flag({"ALLOW_INSECURE_HTTP": "0"}) is False
    assert flag({"ALLOW_INSECURE_HTTP": ""}) is False
    assert flag({"ALLOW_INSECURE_HTTP": "2"}) is False
    assert flag({}) is False


def test_redirect_handler_blocks_token_leak_to_other_origin_and_downgrade():
    handler = agent._NoCrossOriginRedirectHandler()
    request = urllib.request.Request(
        "https://api.example.com/api/v1/screen-time/reports",
        data=b"{}",
        method="POST",
        headers={"Authorization": "Bearer secret-token"},
    )
    # Cross-origin redirect: never followed (urllib would forward the token).
    assert (
        handler.redirect_request(
            request, None, 302, "Found", {}, "https://evil.example.com/steal"
        )
        is None
    )
    # Same host but HTTPS -> HTTP downgrade: never followed either.
    assert (
        handler.redirect_request(
            request, None, 302, "Found", {}, "http://api.example.com/steal"
        )
        is None
    )
    # Different port is a different origin too.
    assert (
        handler.redirect_request(
            request, None, 302, "Found", {}, "https://api.example.com:9999/x"
        )
        is None
    )
    # Same-origin redirect is followed and keeps the Authorization header.
    followed = handler.redirect_request(
        request,
        None,
        302,
        "Found",
        {},
        "https://api.example.com/api/v1/screen-time/reports/",
    )
    assert followed is not None
    assert followed.get_header("Authorization") == "Bearer secret-token"


def test_send_report_refuses_insecure_base_without_touching_network(monkeypatch):
    def boom_opener():
        raise AssertionError("network must not be touched for a rejected base URL")

    monkeypatch.setattr(agent, "_build_opener", boom_opener)
    assert agent.send_report("http://api.example.com", "token", {}) is False
    assert agent.send_report("http://127.0.0.1:8000", "token", {}) is False
    assert agent.send_report("https://user:pass@api.example.com", "token", {}) is False


def test_send_report_fails_closed_when_redirect_is_refused(monkeypatch):
    class RefusingOpener:
        def open(self, request, timeout=None):
            raise urllib.error.HTTPError(
                request.full_url, 302, "Found", hdrs=None, fp=None
            )

    monkeypatch.setattr(agent, "_build_opener", lambda: RefusingOpener())
    assert agent.send_report("https://api.example.com", "token", {}) is False


def test_sync_tick_rejects_http_base_and_never_queues(tmp_path, monkeypatch):
    def boom_send(*args, **kwargs):
        raise AssertionError("send_report must not run for a rejected base URL")

    monkeypatch.setattr(agent, "send_report", boom_send)
    queue_path = tmp_path / "queue.json"
    config = {
        "API_BASE_URL": "http://api.example.com",
        "DEVICE_TOKEN": "token",
        "QUEUE_FILE": str(queue_path),
    }
    assert agent.sync_tick(config, {"total_screen_time_seconds": 1}) is False
    assert OfflineQueue(queue_path).load() == []


def test_sync_tick_allows_loopback_http_only_with_explicit_flag(tmp_path, monkeypatch):
    seen: dict = {}

    def fake_send(api_base, token, payload, *, timeout=20, allow_insecure_http=False):
        seen["base"] = api_base
        seen["allow_http"] = allow_insecure_http
        return True

    monkeypatch.setattr(agent, "send_report", fake_send)
    queue_path = tmp_path / "queue.json"
    config = {
        "API_BASE_URL": "http://127.0.0.1:8000/",
        "DEVICE_TOKEN": "token",
        "QUEUE_FILE": str(queue_path),
        "ALLOW_INSECURE_HTTP": "1",
    }
    assert agent.sync_tick(config, {"total_screen_time_seconds": 1}) is True
    assert seen == {"base": "http://127.0.0.1:8000", "allow_http": True}
    assert OfflineQueue(queue_path).load() == []
