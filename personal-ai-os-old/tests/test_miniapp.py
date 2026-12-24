"""Tests for the Telegram Mini App REST API, auth and static assets."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from datetime import timedelta
from urllib.parse import urlencode

import httpx
import pytest

import app.config
from app.api.auth import get_current_user_id, validate_telegram_init_data
from app.core.time import utcnow
from app.db.engine import close_db, init_db
from app.main import app as fastapi_app

OWNER_ID = 12345


def make_init_data(
    user_id: int,
    bot_token: str,
    *,
    auth_date: int | None = None,
    extra: dict[str, str] | None = None,
) -> str:
    """Build a correctly signed Telegram WebApp initData string."""
    fields = {
        "auth_date": str(int(time.time()) if auth_date is None else auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(
            {"id": user_id, "first_name": "Owner", "username": "owner"},
            separators=(",", ":"),
        ),
    }
    if extra:
        fields.update(extra)
    data_check_string = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    signature = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": signature})


def test_validate_telegram_init_data():
    token = "123456:TEST-TOKEN"
    init_data = make_init_data(OWNER_ID, token)
    parsed = validate_telegram_init_data(init_data, token)
    assert parsed["user"]["id"] == OWNER_ID

    # Tampered payload fails
    with pytest.raises(ValueError, match="invalid signature"):
        validate_telegram_init_data(init_data.replace("Owner", "Hacker"), token)

    # Wrong token fails
    with pytest.raises(ValueError, match="invalid signature"):
        validate_telegram_init_data(init_data, "999:OTHER")

    # Expired auth_date fails
    old = make_init_data(OWNER_ID, token, auth_date=int(time.time()) - 3 * 86400)
    with pytest.raises(ValueError, match="expired"):
        validate_telegram_init_data(old, token, max_age_seconds=3600)

    # Missing hash / empty input fail
    with pytest.raises(ValueError):
        validate_telegram_init_data("", token)
    with pytest.raises(ValueError, match="missing hash"):
        validate_telegram_init_data("user=%7B%22id%22%3A1%7D&auth_date=1", token)


@pytest.fixture
async def api_env(tmp_path):
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH
    original_backup = settings.BACKUP_DIR
    settings.DATABASE_PATH = tmp_path / "api.db"
    settings.BACKUP_DIR = tmp_path / "backups"

    await init_db()
    fastapi_app.dependency_overrides.clear()

    transport = httpx.ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

    fastapi_app.dependency_overrides.clear()
    await close_db()
    settings.DATABASE_PATH = original_db
    settings.BACKUP_DIR = original_backup


@pytest.fixture
async def api_client(api_env):
    async def _owner() -> int:
        return OWNER_ID

    fastapi_app.dependency_overrides[get_current_user_id] = _owner
    return api_env


async def test_api_requires_valid_telegram_auth(api_env):
    # No initData -> 401
    resp = await api_env.get("/api/me")
    assert resp.status_code == 401

    # Bogus initData -> 401
    resp = await api_env.get("/api/me", headers={"X-Telegram-Init-Data": "foo=bar&hash=deadbeef"})
    assert resp.status_code == 401

    # Valid signature for a non-owner -> 403
    settings = app.config.get_settings()
    other = make_init_data(settings.OWNER_TELEGRAM_ID + 1, settings.bot_token)
    resp = await api_env.get("/api/me", headers={"X-Telegram-Init-Data": other})
    assert resp.status_code == 403

    # Valid signature for the owner -> 200
    owner = make_init_data(settings.OWNER_TELEGRAM_ID, settings.bot_token)
    resp = await api_env.get("/api/me", headers={"X-Telegram-Init-Data": owner})
    assert resp.status_code == 200
    body = resp.json()
    assert body["telegram_id"] == settings.OWNER_TELEGRAM_ID
    assert body["timezone"] == settings.TIMEZONE


async def test_static_miniapp_assets_served(api_env):
    page = await api_env.get("/app/")
    assert page.status_code == 200
    assert "Personal AI OS" in page.text

    # React build references hashed assets under ./assets/
    assert "./assets/" in page.text
    assert ".js" in page.text
    assert ".css" in page.text

    favicon = await api_env.get("/app/favicon.svg")
    assert favicon.status_code == 200

    meta = await api_env.get("/api/meta")
    assert meta.status_code == 200
    assert "Note" in meta.json()["entry_types"]


async def test_tasks_api_flow_and_undo(api_client):
    due = (utcnow() + timedelta(hours=3)).isoformat()
    created = await api_client.post(
        "/api/tasks",
        json={
            "title": "Мини-апп задача",
            "description": "Проверка API",
            "due_at": due,
            "priority": 1,
            "reminder_mode": "auto",
        },
    )
    assert created.status_code == 201, created.text
    task = created.json()
    task_id = task["id"]
    assert task["title"] == "Мини-апп задача"
    assert task["due_at"] is not None
    assert task["due_local"] is not None
    assert task["priority"] == 1

    listing = await api_client.get("/api/tasks", params={"status": "open"})
    assert listing.status_code == 200
    assert any(t["id"] == task_id for t in listing.json()["items"])

    dashboard = await api_client.get("/api/dashboard")
    assert dashboard.status_code == 200
    dash = dashboard.json()
    assert dash["stats"]["open_tasks"] == 1
    assert dash["stats"]["pending_reminders"] == 2  # at due and 1 hour before

    # Complete -> cancels reminders, status done
    completed = await api_client.post(f"/api/tasks/{task_id}/complete")
    assert completed.status_code == 200
    assert completed.json()["status"] == "done"

    reminders = await api_client.get("/api/reminders", params={"status": "pending"})
    assert reminders.json()["items"] == []

    # Undo completion -> back to todo with reminders restored
    undo = await api_client.post("/api/undo")
    assert undo.status_code == 200
    assert undo.json()["success"] is True

    restored = await api_client.get(f"/api/tasks/{task_id}")
    assert restored.status_code == 200
    assert restored.json()["status"] == "todo"
    assert restored.json()["completed_at"] is None
    reminders = await api_client.get("/api/reminders", params={"status": "pending"})
    assert len(reminders.json()["items"]) == 2

    # Edit title and priority
    patched = await api_client.patch(
        f"/api/tasks/{task_id}",
        json={"title": "Обновлённая задача", "priority": 3, "reminder_mode": "off"},
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Обновлённая задача"
    assert patched.json()["priority"] == 3
    assert patched.json()["reminder_mode"] == "off"

    # Delete -> hidden, undo restores
    deleted = await api_client.delete(f"/api/tasks/{task_id}")
    assert deleted.status_code == 200 and deleted.json()["ok"] is True
    assert (await api_client.get(f"/api/tasks/{task_id}")).status_code == 404
    assert (await api_client.post("/api/undo")).json()["success"] is True
    assert (await api_client.get(f"/api/tasks/{task_id}")).status_code == 200


async def test_entries_api_flow(api_client):
    created = await api_client.post(
        "/api/entries",
        json={
            "type": "Idea",
            "title": "Идея для мини-апп",
            "description": "Описание идеи",
            "priority": 2,
            "tags": ["работа", "идеи"],
            "details": {"key": "value"},
            "personal_notes": "Секретная заметка",
            "status_title": "New",
        },
    )
    assert created.status_code == 201, created.text
    entry = created.json()
    entry_id = entry["id"]
    assert entry["type"] == "Idea"
    assert entry["status_title"] == "New"
    assert entry["tags"] == ["работа", "идеи"]
    assert entry["details"] == {"key": "value"}
    assert entry["personal_notes"] == "Секретная заметка"

    # Patch status, tags, details and title
    patched = await api_client.patch(
        f"/api/entries/{entry_id}",
        json={
            "title": "Идея обновлена",
            "status_title": "In Progress",
            "priority": 1,
            "tags": ["новое"],
            "details": {"x": 1},
            "personal_notes": "Другая заметка",
        },
    )
    assert patched.status_code == 200, patched.text
    data = patched.json()
    assert data["title"] == "Идея обновлена"
    assert data["status_title"] == "In Progress"
    assert data["tags"] == ["новое"]
    assert data["details"] == {"x": 1}
    assert data["personal_notes"] == "Другая заметка"

    # Invalid status rejected
    bad = await api_client.patch(f"/api/entries/{entry_id}", json={"status_title": "Nope"})
    assert bad.status_code == 422

    # Filter + search
    listing = await api_client.get("/api/entries", params={"type": "Idea"})
    assert listing.status_code == 200
    assert listing.json()["count"] == 1
    search = await api_client.get("/api/search", params={"q": "обновлена"})
    assert search.status_code == 200
    assert any(e["id"] == entry_id for e in search.json()["entries"])

    # Unknown type filter returns none
    other = await api_client.get("/api/entries", params={"type": "Movie"})
    assert other.json()["items"] == []

    # Delete + undo
    deleted = await api_client.delete(f"/api/entries/{entry_id}")
    assert deleted.status_code == 200
    assert (await api_client.get(f"/api/entries/{entry_id}")).status_code == 404
    assert (await api_client.post("/api/undo")).json()["success"] is True
    assert (await api_client.get(f"/api/entries/{entry_id}")).status_code == 200


async def test_reminders_api_flow(api_client):
    future = (utcnow() + timedelta(hours=2)).isoformat()
    created = await api_client.post(
        "/api/reminders",
        json={"message_text": "Позвонить врачу", "scheduled_at": future},
    )
    assert created.status_code == 201, created.text
    reminder = created.json()
    assert reminder["message_text"] == "Позвонить врачу"
    assert reminder["status"] == "pending"
    assert reminder["scheduled_local"] is not None

    pending = await api_client.get("/api/reminders", params={"status": "pending"})
    assert any(r["id"] == reminder["id"] for r in pending.json()["items"])

    # Past reminders rejected
    past = await api_client.post(
        "/api/reminders",
        json={
            "message_text": "Прошлое",
            "scheduled_at": (utcnow() - timedelta(hours=1)).isoformat(),
        },
    )
    assert past.status_code == 422

    cancelled = await api_client.delete(f"/api/reminders/{reminder['id']}")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    pending = await api_client.get("/api/reminders", params={"status": "pending"})
    assert all(r["id"] != reminder["id"] for r in pending.json()["items"])


async def test_dashboard_search_backup_and_meta(api_client, tmp_path):
    future = (utcnow() + timedelta(hours=1)).isoformat()
    await api_client.post("/api/tasks", json={"title": "Сегодняшняя задача", "due_at": future})
    await api_client.post("/api/entries", json={"type": "Note", "title": "Уникальная заметка"})

    dashboard = await api_client.get("/api/dashboard")
    assert dashboard.status_code == 200
    dash = dashboard.json()
    assert dash["today_label"]
    assert dash["now_local"]
    assert dash["stats"]["open_tasks"] == 1
    assert dash["stats"]["entries"] == 1
    assert len(dash["open_tasks"]) == 1
    assert len(dash["entries"]) == 1

    search = await api_client.get("/api/search", params={"q": "Уникальная"})
    assert search.status_code == 200
    assert len(search.json()["entries"]) == 1
    assert search.json()["tasks"] == []

    # Empty search returns empty lists
    empty = await api_client.get("/api/search", params={"q": "   "})
    assert empty.json() == {"entries": [], "tasks": [], "query": ""}

    backup = await api_client.post("/api/backup")
    assert backup.status_code == 200, backup.text
    payload = backup.json()
    assert payload["ok"] is True
    backup_dir = app.config.get_settings().BACKUP_DIR
    assert (backup_dir / payload["sqlite"]).is_file()
    assert (backup_dir / payload["json"]).is_file()

    meta = await api_client.get("/api/meta")
    assert meta.json()["entry_statuses"][0] == "New"
    assert "todo" in meta.json()["task_statuses"]


def test_extract_poster_url_cleans_wikimedia_urls():
    from app.services import posters

    html = (
        '<table class="infobox"><tr><td>'
        '<img src="//upload.wikimedia.org/wikipedia/commons/thumb/a/a4/Flag_of_the_United_States.svg/20px-Flag_of_the_United_States.svg.png">'
        '<a href="/wiki/File:Dune.jpg"><img src="//thumb.wikimedia.org/wikipedia/en/thumb/7/7b/Dune_Part_Three_poster.jpg/250px-Dune_Part_Three_poster.jpg?utm_source=en.wikipedia.org&amp;utm_campaign=parser"></a>'
        "</td></tr></table>"
        '<img src="https://example.com/other.jpg">'
    )
    assert (
        posters.extract_poster_url(html)
        == "https://thumb.wikimedia.org/wikipedia/en/thumb/7/7b/Dune_Part_Three_poster.jpg/250px-Dune_Part_Three_poster.jpg"
    )

    html2 = '<img src="//upload.wikimedia.org/wikipedia/en/b/bc/Interstellar_film_poster.jpg?utm_source=x">'
    assert (
        posters.extract_poster_url(html2)
        == "https://upload.wikimedia.org/wikipedia/en/b/bc/Interstellar_film_poster.jpg"
    )
    assert posters.extract_poster_url("<p>no images here</p>") is None
    assert posters.clean_title(" «Дюна: Часть третья» (2026) ") == "Дюна: Часть третья"


async def test_entry_auto_image_create_update_and_manual(api_client, monkeypatch):
    from app.services import posters

    calls: list[tuple[str, str]] = []

    async def fake_fetch(entry_type: str, title: str) -> str:
        calls.append((entry_type, title))
        return f"https://example.test/poster-{len(calls)}.jpg"

    monkeypatch.setattr(posters, "fetch_poster", fake_fetch)

    # Non-visual types never trigger a poster lookup
    note = await api_client.post("/api/entries", json={"type": "Note", "title": "Без картинки"})
    assert note.status_code == 201
    assert note.json()["image_url"] is None
    assert calls == []

    # Movie gets an automatic poster
    movie = await api_client.post(
        "/api/entries",
        json={"type": "Movie", "title": "Дюна: Часть третья", "status_title": "New"},
    )
    assert movie.status_code == 201, movie.text
    created = movie.json()
    movie_id = created["id"]
    assert created["image_url"] == "https://example.test/poster-1.jpg"
    assert calls == [("Movie", "Дюна: Часть третья")]

    # Description-only edit keeps the poster and does not refetch
    patched = await api_client.patch(f"/api/entries/{movie_id}", json={"description": "Новое описание"})
    assert patched.status_code == 200
    assert patched.json()["image_url"] == "https://example.test/poster-1.jpg"
    assert len(calls) == 1

    # Title change refreshes the poster automatically
    patched = await api_client.patch(f"/api/entries/{movie_id}", json={"title": "Интерстеллар"})
    assert patched.status_code == 200
    assert patched.json()["image_url"] == "https://example.test/poster-2.jpg"
    assert calls[-1] == ("Movie", "Интерстеллар")

    # Explicit image_url overrides auto lookup and survives title edits
    manual = await api_client.post(
        "/api/entries",
        json={
            "type": "Movie",
            "title": "Ручной постер",
            "image_url": "https://example.test/manual.jpg",
        },
    )
    assert manual.status_code == 201, manual.text
    manual_id = manual.json()["id"]
    assert manual.json()["image_url"] == "https://example.test/manual.jpg"
    assert len(calls) == 2

    patched = await api_client.patch(
        f"/api/entries/{manual_id}",
        json={"title": "Ручной постер 2", "image_url": "https://example.test/manual2.jpg"},
    )
    assert patched.status_code == 200
    assert patched.json()["image_url"] == "https://example.test/manual2.jpg"
    assert len(calls) == 2

    # Clearing the image explicitly does not trigger auto lookup
    cleared = await api_client.patch(f"/api/entries/{manual_id}", json={"image_url": None})
    assert cleared.status_code == 200
    assert cleared.json()["image_url"] is None
    assert len(calls) == 2

    # Non-http image URLs are rejected
    bad = await api_client.post(
        "/api/entries",
        json={"type": "Movie", "title": "Плохой URL", "image_url": "javascript:alert(1)"},
    )
    assert bad.status_code == 422
