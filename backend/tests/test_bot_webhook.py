"""Webhook security, message routing, persistent album state and bot commands."""

import hashlib
import re
import socket
from datetime import timedelta

import httpx
import pytest
from aiogram import types
from sqlalchemy import select

from app.bot.app import TelegramBotApp
from app.bot.state import PendingStateStore
from app.core.config import Settings
from app.core.paths import uploads_root
from app.core.time import utc_now
from app.db import Capture, Device, PendingState, session_scope
from app.db.repositories import DeviceRepository, UserRepository
from app.main import create_app
from app.services.uploads import UploadTooLargeError

OWNER_ID = 777
SECRET = "test-secret-token"


class FakeGateway:
    def __init__(self, files: dict[str, tuple[bytes, str | None]] | None = None) -> None:
        self.messages: list[dict] = []
        self.edits: list[dict] = []
        self.files = files or {}
        self.webhooks: list[tuple[str, str]] = []
        self._next_message_id = 1

    async def send_message(self, chat_id: int, text: str, *, reply_markup=None) -> int:
        message_id = self._next_message_id
        self._next_message_id += 1
        self.messages.append(
            {
                "message_id": message_id,
                "chat_id": chat_id,
                "text": text,
                "reply_markup": reply_markup,
            }
        )
        return message_id

    async def edit_message_text(
        self, chat_id: int, message_id: int, text: str, *, reply_markup=None
    ) -> bool:
        self.edits.append(
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "text": text,
                "reply_markup": reply_markup,
            }
        )
        return True

    async def download_file(self, file_id: str, *, max_bytes: int) -> tuple[bytes, str | None]:
        data, filename = self.files[file_id]
        if len(data) > max_bytes:
            raise UploadTooLargeError("File is too large")
        return data, filename

    async def set_webhook(self, url: str, secret_token: str) -> bool:
        self.webhooks.append((url, secret_token))
        return True


def bot_settings(**overrides) -> Settings:
    values = {
        "telegram_bot_token": "123456:TESTTOKEN",
        "owner_telegram_id": OWNER_ID,
        "webhook_secret": SECRET,
        "public_base_url": "https://example.org",
    }
    values.update(overrides)
    return Settings(**values)


def make_app(database, gateway: FakeGateway | None = None, **overrides):
    app = create_app(bot_settings(**overrides), database)
    app.state.bot.gateway = gateway or FakeGateway()
    return app


def make_update(
    text: str | None = None,
    *,
    user_id: int = OWNER_ID,
    update_id: int = 1,
    photo: list[dict] | None = None,
    voice: dict | None = None,
    audio: dict | None = None,
    caption: str | None = None,
    media_group_id: str | None = None,
) -> dict:
    message: dict = {
        "message_id": update_id,
        "date": 1700000000,
        "chat": {"id": user_id, "type": "private"},
        "from": {"id": user_id, "is_bot": False, "first_name": "Owner"},
    }
    if text is not None:
        message["text"] = text
    if photo is not None:
        message["photo"] = photo
    if voice is not None:
        message["voice"] = voice
    if audio is not None:
        message["audio"] = audio
    if caption is not None:
        message["caption"] = caption
    if media_group_id is not None:
        message["media_group_id"] = media_group_id
    return {"update_id": update_id, "message": message}


async def post(client: httpx.AsyncClient, payload: dict, secret: str | None = SECRET):
    headers = {}
    if secret is not None:
        headers["X-Telegram-Bot-Api-Secret-Token"] = secret
    return await client.post("/webhook", json=payload, headers=headers)


async def get_captures(database) -> list[Capture]:
    async with session_scope(database) as session:
        return list((await session.scalars(select(Capture).order_by(Capture.id))).all())


@pytest.mark.asyncio
async def test_webhook_fails_closed_without_or_with_wrong_secret(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update("hi"), secret=None)).status_code == 403
        assert (await post(client, make_update("hi"), secret="wrong")).status_code == 403
        assert (await post(client, make_update("hi"))).status_code == 200
    captures = await get_captures(database)
    assert len(captures) == 1 and captures[0].source == "text"
    assert len(gateway.messages) == 1


@pytest.mark.asyncio
async def test_webhook_rejects_missing_secret_configuration(database):
    app = create_app(
        bot_settings(webhook_secret=None), database
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update("hi"), secret="anything")).status_code == 403
        assert (await post(client, make_update("hi"), secret="")).status_code == 403


@pytest.mark.asyncio
async def test_webhook_ignores_other_telegram_ids(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await post(client, make_update("/start", user_id=999))
    assert response.status_code == 403
    assert await get_captures(database) == []
    assert gateway.messages == []
    # Defense in depth: the dispatcher middleware also drops non-owner updates.
    direct = TelegramBotApp(bot_settings(), database, gateway=gateway)
    await direct.process_update(types.Update.model_validate(make_update("/help", user_id=42)))
    assert gateway.messages == []


@pytest.mark.asyncio
async def test_routing_text_video_and_link(database, monkeypatch):
    def public_dns(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", public_dns)
    gateway = FakeGateway()
    app = make_app(database, gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update("купить хлеб и молоко"))).status_code == 200
        assert (
            await post(client, make_update("смотреть https://www.youtube.com/watch?v=abc123"))
        ).status_code == 200
        assert (await post(client, make_update("https://vt.tiktok.com/ZS123/"))).status_code == 200
        assert (
            await post(client, make_update("https://www.instagram.com/reel/xyz/"))
        ).status_code == 200
        assert (
            await post(client, make_update("почитать https://example.org/post"))
        ).status_code == 200
    captures = await get_captures(database)
    assert [capture.source for capture in captures] == [
        "text",
        "video",
        "video",
        "video",
        "link",
    ]
    assert captures[0].payload["text"] == "купить хлеб и молоко"
    assert captures[1].payload["url"] == "https://www.youtube.com/watch?v=abc123"
    assert captures[4].payload["url"] == "https://example.org/post"
    assert len(gateway.messages) == 5


@pytest.mark.asyncio
async def test_ssrf_private_link_is_blocked_and_stored_as_clarification(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await post(client, make_update("открой http://127.0.0.1:8000/admin"))
    assert response.status_code == 200
    assert await get_captures(database) == []
    assert "не прошла проверку" in gateway.messages[0]["text"]
    async with session_scope(database) as session:
        state = await session.scalar(
            select(PendingState).where(PendingState.user_id.is_not(None))
        )
        assert state is not None and state.kind == "clarification"
    # Next valid text clears the clarification and is accepted normally.
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await post(client, make_update("просто заметка"))
    assert [c.source for c in await get_captures(database)] == ["text"]
    async with session_scope(database) as session:
        assert await session.scalar(select(PendingState)) is None


@pytest.mark.asyncio
async def test_html_escaping_of_user_input(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    payload = '<script>alert("x")</script> & <b>жирный</b>'
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update(payload))).status_code == 200
    captures = await get_captures(database)
    assert captures[0].payload["text"] == payload  # stored raw, escaped only in HTML replies
    reply = gateway.messages[0]["text"]
    assert "&lt;script&gt;" in reply
    assert "&lt;b&gt;" in reply
    assert "&amp;" in reply
    assert "<script>" not in reply

    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(OWNER_ID, is_owner=True)
        device = await DeviceRepository(session).register(
            owner.id, "<img src=x onerror=alert(1)> & Phone", "ios"
        )
        await DeviceRepository(session).issue_token(device)
    gateway.messages.clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await post(client, make_update("/devices"))
    reply = gateway.messages[0]["text"]
    assert "&lt;img" in reply and "&amp; Phone" in reply
    assert "<img" not in reply


@pytest.mark.asyncio
async def test_photo_voice_and_oversized_file(database, capture_paths):
    jpeg = b"\xff\xd8\xff" + b"x" * 20
    ogg = b"OggS" + b"y" * 20
    gateway = FakeGateway(
        {
            "photo-1": (jpeg, "photo.jpg"),
            "voice-1": (ogg, "voice.ogg"),
            "huge": (b"z" * (9 * 1024 * 1024), "photo.jpg"),
        }
    )
    app = make_app(database, gateway, album_settle_seconds=0.0)
    photo = [
        {
            "file_id": "photo-1",
            "file_unique_id": "u1",
            "width": 100,
            "height": 100,
            "file_size": len(jpeg),
        }
    ]
    voice = {
        "file_id": "voice-1",
        "file_unique_id": "u2",
        "duration": 2,
        "mime_type": "audio/ogg",
        "file_size": len(ogg),
    }
    huge = [{"file_id": "huge", "file_unique_id": "u3", "width": 100, "height": 100}]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await post(client, make_update(photo=photo, caption="котик & <б>"))
        await post(client, make_update(voice=voice, caption="заметка <b>голос</b>"))
        await post(client, make_update(photo=huge, update_id=3))
    captures = await get_captures(database)
    assert [c.source for c in captures] == ["photo", "voice"]
    assert captures[0].payload["caption"] == "котик & <б>"
    assert captures[1].payload["caption"] == "заметка <b>голос</b>"
    stored_photo = captures[0].payload["images"][0]["path"]
    stored_voice = captures[1].payload["audio"]["path"]
    assert str(uploads_root()) in stored_photo and str(uploads_root()) in stored_voice
    assert "&lt;b&gt;" in gateway.messages[1]["text"]
    assert any("Не удалось принять файл" in msg["text"] for msg in gateway.messages)


@pytest.mark.asyncio
async def test_album_persists_in_pending_states_across_handler_instances(database, capture_paths):
    jpeg = b"\xff\xd8\xff" + b"a" * 15
    files = {
        "p1": (jpeg, "p1.jpg"),
        "p2": (jpeg + b"b", "p2.jpg"),
    }
    gateway1 = FakeGateway(files)
    gateway2 = FakeGateway(files)
    settings = bot_settings()
    first = TelegramBotApp(settings, database, gateway=gateway1, album_settle_seconds=10.0)
    second = TelegramBotApp(settings, database, gateway=gateway2, album_settle_seconds=10.0)
    group = "group-42"
    first_part = make_update(
        photo=[{"file_id": "p1", "file_unique_id": "up1", "width": 10, "height": 10}],
        media_group_id=group,
        update_id=1,
    )
    second_part = make_update(
        photo=[{"file_id": "p2", "file_unique_id": "up2", "width": 10, "height": 10}],
        media_group_id=group,
        caption="два фото & <b>",
        update_id=2,
    )
    await first.process_update(types.Update.model_validate(first_part))
    assert await get_captures(database) == []
    async with session_scope(database) as session:
        album = await session.scalar(select(PendingState).where(PendingState.kind == "album"))
        assert album is not None and len(album.payload["items"]) == 1
    await second.process_update(types.Update.model_validate(second_part))
    assert await get_captures(database) == []
    await second.finalize_due_albums(now=utc_now() + timedelta(seconds=11))
    captures = await get_captures(database)
    assert len(captures) == 1 and captures[0].source == "photo"
    assert len(captures[0].payload["images"]) == 2
    assert captures[0].payload["caption"] == "два фото & <b>"
    assert "&lt;b&gt;" in gateway2.messages[0]["text"]
    async with session_scope(database) as session:
        album = await session.scalar(select(PendingState).where(PendingState.kind == "album"))
        assert album is None


@pytest.mark.asyncio
async def test_prune_expired_pending_states_removes_files(database, capture_paths):
    jpeg = b"\xff\xd8\xff" + b"c" * 12
    store = PendingStateStore(database)
    now = utc_now()
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(OWNER_ID, is_owner=True)
        user_id = owner.id
    await store.append_album_item(
        user_id,
        "stale-group",
        {"path": str(uploads_root() / "stale.jpg"), "mime_type": "image/jpeg"},
        settle_seconds=0,
        now=now,
    )
    stale_file = uploads_root() / "stale.jpg"
    stale_file.write_bytes(jpeg)
    async with session_scope(database) as session:
        state = await session.scalar(select(PendingState).where(PendingState.kind == "album"))
        state.expires_at = now - timedelta(seconds=1)
    assert await store.prune_expired(now=now) == 1
    assert not stale_file.exists()
    async with session_scope(database) as session:
        assert await session.scalar(select(PendingState)) is None


@pytest.mark.asyncio
async def test_device_add_returns_token_once_and_stores_only_sha256(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update("/device_add iPhone ios"))).status_code == 200
        token = re.search(r"<code>([^<]+)</code>", gateway.messages[0]["text"]).group(1)
        assert len(token) > 20
        gateway.messages.clear()
        await post(client, make_update("/devices"))
    assert token not in gateway.messages[0]["text"]
    async with session_scope(database) as session:
        device = await session.scalar(select(Device))
        assert device is not None
        assert device.name == "iPhone" and device.platform == "ios"
        assert device.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert device.token_hash != token
    gateway.messages.clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await post(client, make_update("/device_add"))
    assert "Использование" in gateway.messages[0]["text"]


@pytest.mark.asyncio
async def test_start_help_and_today_commands(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(OWNER_ID, is_owner=True)
    assert owner.id > 0
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await post(client, make_update("/start"))
        await post(client, make_update("/help"))
        await post(client, make_update("/today"))
    start, help_msg, today = gateway.messages
    assert start["reply_markup"] is not None
    assert start["reply_markup"].inline_keyboard[0][0].web_app.url == "https://example.org"
    assert "/review" in help_msg["text"]
    assert "Europe/Chisinau" in today["text"] and "Screen Time" in today["text"]


@pytest.mark.asyncio
async def test_webhook_setup_registers_url_and_secret(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    assert await app.state.bot.setup_webhook() is True
    assert gateway.webhooks == [("https://example.org/webhook", SECRET)]


@pytest.mark.asyncio
async def test_scheduler_jobs_registered_with_manager(database):
    app = make_app(database)
    async with app.router.lifespan_context(app):
        jobs = app.state.worker_manager.scheduler.jobs
        assert {"weekly_review", "due_reminders", "pending_states_cleanup"} <= set(jobs)


@pytest.mark.asyncio
async def test_close_closes_bot_session(database):
    app = make_app(database)

    class FakeSession:
        closed = False

        async def close(self):
            self.closed = True

    fake = FakeSession()
    app.state.bot.bot.session = fake
    await app.state.bot.close()
    assert fake.closed is True


@pytest.mark.asyncio
async def test_cancel_command_with_and_without_clarification(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update("/cancel"))).status_code == 200
        assert gateway.messages[0]["text"] == "Отменять нечего."
        assert await get_captures(database) == []

        await post(client, make_update("http://127.0.0.1:8000/admin", update_id=2))
        assert (await post(client, make_update("/cancel", update_id=3))).status_code == 200
        assert gateway.messages[-1]["text"] == "Отменил."
        assert await get_captures(database) == []
    async with session_scope(database) as session:
        assert await session.scalar(select(PendingState)) is None


@pytest.mark.asyncio
async def test_start_hides_mini_app_button_for_http_url(database):
    gateway = FakeGateway()
    app = make_app(database, gateway, public_base_url="http://example.org")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update("/start"))).status_code == 200
    assert gateway.messages[0]["reply_markup"] is None


@pytest.mark.asyncio
async def test_device_revoke_command(database):
    gateway = FakeGateway()
    app = make_app(database, gateway)
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(OWNER_ID, is_owner=True)
        repository = DeviceRepository(session)
        device = await repository.register(user.id, "iPhone", "ios")
        token = await repository.issue_token(device)
        device_id = device.id
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # Missing / malformed argument -> usage hint, nothing revoked.
        assert (await post(client, make_update("/device_revoke"))).status_code == 200
        assert "Использование" in gateway.messages[-1]["text"]
        assert (await post(client, make_update("/device_revoke abc"))).status_code == 200
        assert "Использование" in gateway.messages[-1]["text"]
        # Unknown id -> clear "not found", nothing revoked.
        assert (await post(client, make_update("/device_revoke 9999"))).status_code == 200
        assert "не найдено" in gateway.messages[-1]["text"]
        # Happy path: token revoked in DB, old token no longer resolves.
        assert (
            await post(client, make_update(f"/device_revoke {device_id}"))
        ).status_code == 200
        assert "отозван" in gateway.messages[-1]["text"]
    async with session_scope(database) as session:
        stored = await session.get(Device, device_id)
        assert stored is not None and stored.revoked_at is not None
        assert await DeviceRepository(session).get_by_token(token) is None


@pytest.mark.asyncio
async def test_album_transfer_to_capture_queue_is_atomic(database, monkeypatch):
    """Capture creation + pending_states deletion commit together or not at all."""
    from app.db.repositories import CaptureRepository as CapturesRepo

    moment = utc_now()
    store = PendingStateStore(database)
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(OWNER_ID, is_owner=True)
        user_id = user.id
    await store.append_album_item(
        user_id,
        "album-atomic",
        {"path": "data/uploads/photo.jpg", "mime_type": "image/jpeg"},
        caption="семья",
        settle_seconds=1,
        now=moment,
    )
    later = moment + timedelta(seconds=30)

    async def boom_create(self, *args, **kwargs):
        raise RuntimeError("simulated failure between capture and cleanup")

    monkeypatch.setattr(CapturesRepo, "create", boom_create)
    with pytest.raises(RuntimeError):
        await store.transfer_due_albums(owner_telegram_id=OWNER_ID, now=later)
    # Nothing committed: the pending album survives and no capture exists,
    # so a retry after the failure cannot lose the photos.
    assert await get_captures(database) == []
    async with session_scope(database) as session:
        states = list((await session.scalars(select(PendingState))).all())
        assert len(states) == 1 and states[0].kind == "album"
    monkeypatch.undo()

    transferred = await store.transfer_due_albums(owner_telegram_id=OWNER_ID, now=later)
    assert len(transferred) == 1 and transferred[0]["count"] == 1
    captures = await get_captures(database)
    assert len(captures) == 1 and captures[0].source == "photo"
    assert captures[0].payload["caption"] == "семья"
    async with session_scope(database) as session:
        assert (await session.scalars(select(PendingState))).all() == []
    # A second transfer queues nothing again (no duplicate capture).
    assert await store.transfer_due_albums(owner_telegram_id=OWNER_ID, now=later) == []
    assert len(await get_captures(database)) == 1


@pytest.mark.asyncio
async def test_aiogram_gateway_does_not_drop_pending_updates_on_webhook_setup():
    from app.bot.gateway import AiogramGateway

    gateway = AiogramGateway("123456:TESTTOKEN")
    captured: dict = {}

    class StubBot:
        async def set_webhook(self, **kwargs):
            captured.update(kwargs)
            return True

    gateway.bot = StubBot()
    assert await gateway.set_webhook("https://example.org/webhook", "secret") is True
    assert captured["url"] == "https://example.org/webhook"
    assert captured["drop_pending_updates"] is False
