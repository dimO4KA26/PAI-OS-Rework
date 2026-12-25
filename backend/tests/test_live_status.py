"""Single live Telegram status message edited in place across capture stages."""

import json
import socket
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNotFound,
)
from aiogram.methods import EditMessageText

from app.ai import AIProviderError, AIResponse, AIRole
from app.bot.gateway import AiogramGateway
from app.bot.status import (
    STATUS_CREATING_CARD,
    STATUS_PROCESSING_LINK,
    STATUS_PROCESSING_VIDEO,
    STATUS_RECEIVED,
    STATUS_TRANSCRIBING,
    CaptureStatusUpdater,
    format_done_message,
)
from app.core.config import Settings
from app.core.time import DEFAULT_TIMEZONE, utc_now
from app.db import Capture, session_scope
from app.db.repositories import DeviceRepository, UserRepository
from app.main import create_app
from app.services.captures import CaptureProcessor, VideoCaptureProcessor
from app.services.video import VideoEnrichment
from app.workers import CaptureWorker, VideoWorker
from tests.test_bot_webhook import OWNER_ID, SECRET, FakeGateway, make_update, post

BOT_TOKEN = "123456:TESTTOKEN"


class FakeAIRouter:
    def __init__(
        self,
        *,
        transcript: str = "Позвонить папе в 21:55",
        classification: dict | None = None,
        audio_error: Exception | None = None,
        text_error: Exception | None = None,
    ) -> None:
        self.transcript = transcript
        self.classification = classification or {
            "kind": "entry",
            "title": "Тестовая заметка",
            "summary": "",
        }
        self.audio_error = audio_error
        self.text_error = text_error

    async def audio(self, audio: bytes, **kwargs) -> AIResponse:
        if self.audio_error is not None:
            raise self.audio_error
        return AIResponse(self.transcript, "groq-test", "whisper-test", AIRole.audio)

    async def text(self, prompt: str) -> AIResponse:
        if self.text_error is not None:
            raise self.text_error
        return AIResponse(
            json.dumps(self.classification, ensure_ascii=False),
            "gemini-test",
            "flash-test",
            AIRole.text,
        )


def make_settings(**overrides) -> Settings:
    values = {
        "telegram_bot_token": BOT_TOKEN,
        "owner_telegram_id": OWNER_ID,
        "webhook_secret": SECRET,
        "public_base_url": "https://example.org",
    }
    values.update(overrides)
    return Settings(**values)


async def issue_device_token(database) -> str:
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(OWNER_ID, is_owner=True)
        device = await DeviceRepository(session).register(owner.id, "iPhone", "ios")
        return await DeviceRepository(session).issue_token(device)


async def get_capture(database, capture_id: int) -> Capture | None:
    async with session_scope(database) as session:
        return await session.get(Capture, capture_id)


@pytest.mark.asyncio
async def test_voice_from_api_sends_once_and_edits_same_message(database, capture_paths):
    token = await issue_device_token(database)
    gateway = FakeGateway()
    app = create_app(make_settings(), database)
    app.state.bot.gateway = gateway

    now_local = utc_now().astimezone(ZoneInfo(DEFAULT_TIMEZONE))
    due_local = now_local.replace(hour=21, minute=55, second=0, microsecond=0)
    router = FakeAIRouter(
        transcript="Позвонить папе в 21:55",
        classification={
            "kind": "task",
            "title": "Позвонить папе",
            "summary": "",
            "due_at": due_local.isoformat(),
            "due_source": "explicit",
        },
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "voice"},
            files={"file": ("voice.m4a", b"ID3voice", "audio/mp4")},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 201, response.text
    capture_id = response.json()["id"]

    capture = await get_capture(database, capture_id)
    assert capture.payload["status_chat_id"] == OWNER_ID
    assert capture.payload["status_message_id"] == 1

    worker = CaptureWorker(database, CaptureProcessor(router), gateway=gateway)
    assert await worker.run_once() == capture_id

    assert len(gateway.messages) == 1
    assert gateway.messages[0]["chat_id"] == OWNER_ID
    assert gateway.messages[0]["text"] == STATUS_RECEIVED

    assert [e["message_id"] for e in gateway.edits] == [1, 1, 1]
    assert [e["chat_id"] for e in gateway.edits] == [OWNER_ID, OWNER_ID, OWNER_ID]
    assert [e["text"] for e in gateway.edits] == [
        STATUS_TRANSCRIBING,
        STATUS_CREATING_CARD,
        "Готово: задача «Позвонить папе» · срок 21:55",
    ]

    done_capture = await get_capture(database, capture_id)
    assert done_capture.status == "done"
    assert done_capture.payload["status_message_id"] == 1


@pytest.mark.asyncio
async def test_voice_from_telegram_sends_once_and_edits_same_message(database, capture_paths):
    ogg = b"OggS" + b"a" * 20
    gateway = FakeGateway({"voice-1": (ogg, "voice.ogg")})
    app = create_app(make_settings(), database)
    app.state.bot.gateway = gateway

    voice = {
        "file_id": "voice-1",
        "file_unique_id": "u-voice",
        "duration": 3,
        "mime_type": "audio/ogg",
        "file_size": len(ogg),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update(voice=voice))).status_code == 200

    router = FakeAIRouter(
        transcript="Заметка из голоса",
        classification={"kind": "entry", "title": "Заметка из голоса", "summary": ""},
    )
    worker = CaptureWorker(database, CaptureProcessor(router), gateway=gateway)
    capture_id = await worker.run_once()
    assert capture_id is not None

    assert len(gateway.messages) == 1
    assert gateway.messages[0]["text"] == STATUS_RECEIVED
    assert [e["message_id"] for e in gateway.edits] == [1, 1, 1]
    assert [e["text"] for e in gateway.edits] == [
        STATUS_TRANSCRIBING,
        STATUS_CREATING_CARD,
        "Готово: заметка «Заметка из голоса»",
    ]


@pytest.mark.asyncio
async def test_text_sends_once_and_edits_creating_card_and_done(database):
    gateway = FakeGateway()
    app = create_app(make_settings(), database)
    app.state.bot.gateway = gateway

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await post(client, make_update("Записать мысль"))).status_code == 200

    router = FakeAIRouter(
        classification={"kind": "entry", "title": "Мысль", "summary": ""}
    )
    worker = CaptureWorker(database, CaptureProcessor(router), gateway=gateway)
    capture_id = await worker.run_once()
    assert capture_id is not None

    assert len(gateway.messages) == 1
    assert gateway.messages[0]["text"] == f"{STATUS_RECEIVED}: Записать мысль"
    assert [e["message_id"] for e in gateway.edits] == [1, 1]
    assert [e["text"] for e in gateway.edits] == [
        STATUS_CREATING_CARD,
        "Готово: заметка «Мысль»",
    ]


@pytest.mark.asyncio
async def test_link_and_video_edit_same_message(database, monkeypatch):
    def public_dns(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", public_dns)
    gateway = FakeGateway()
    app = create_app(make_settings(), database)
    app.state.bot.gateway = gateway

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (
            await post(client, make_update("https://example.org/article", update_id=1))
        ).status_code == 200
        assert (
            await post(client, make_update("https://www.youtube.com/watch?v=abc123", update_id=2))
        ).status_code == 200

    link_worker = CaptureWorker(
        database,
        CaptureProcessor(
            FakeAIRouter(classification={"kind": "entry", "title": "Статья", "summary": ""})
        ),
        gateway=gateway,
    )
    assert await link_worker.run_once() is not None

    class StubPipeline:
        async def run(self, url, *, title_hint="", text_hint=""):
            return VideoEnrichment(
                title="Ролик про Python",
                description="",
                summary="Кратко",
                status="ok",
                metadata={"enrichment_status": "ok"},
            )

    video_processor = VideoCaptureProcessor()
    monkeypatch.setattr(video_processor, "pipeline", lambda: StubPipeline())
    video_worker = VideoWorker(database, video_processor, gateway=gateway)
    assert await video_worker.run_once() is not None

    assert len(gateway.messages) == 2
    link_edits = [e["text"] for e in gateway.edits if e["message_id"] == 1]
    video_edits = [e["text"] for e in gateway.edits if e["message_id"] == 2]
    assert link_edits == [STATUS_PROCESSING_LINK, "Готово: заметка «Статья»"]
    assert video_edits == [STATUS_PROCESSING_VIDEO, "Готово: видео «Ролик про Python»"]


@pytest.mark.asyncio
async def test_processing_error_edits_same_message_without_sending_second(
    database, capture_paths
):
    token = await issue_device_token(database)
    gateway = FakeGateway()
    app = create_app(make_settings(), database)
    app.state.bot.gateway = gateway

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "voice"},
            files={"file": ("voice.m4a", b"ID3voice", "audio/mp4")},
            headers={"Authorization": f"Bearer {token}"},
        )
    assert response.status_code == 201
    capture_id = response.json()["id"]

    router = FakeAIRouter(audio_error=AIProviderError("groq", "Groq 500 upstream failure"))
    worker = CaptureWorker(database, CaptureProcessor(router), gateway=gateway)
    assert await worker.run_once() == capture_id

    assert len(gateway.messages) == 1
    assert [e["message_id"] for e in gateway.edits] == [1, 1]
    assert gateway.edits[0]["text"] == STATUS_TRANSCRIBING
    assert gateway.edits[1]["text"].startswith("Ошибка: ")
    assert "ИИ-сервиса" in gateway.edits[1]["text"]

    failed = await get_capture(database, capture_id)
    assert failed.status == "failed"


@pytest.mark.asyncio
async def test_telegram_failure_on_intake_keeps_201_and_worker_completes(
    database, capture_paths
):
    class BrokenGateway(FakeGateway):
        async def send_message(self, chat_id: int, text: str, *, reply_markup=None):
            raise RuntimeError("Telegram temporarily unavailable")

    token = await issue_device_token(database)
    gateway = BrokenGateway()
    app = create_app(make_settings(), database)
    app.state.bot.gateway = gateway

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        text_resp = await client.post(
            "/api/v1/captures",
            json={"source": "text", "text": "работает даже без Telegram"},
            headers={"Authorization": f"Bearer {token}"},
        )
        upload_resp = await client.post(
            "/api/v1/captures/upload",
            data={"kind": "voice"},
            files={"file": ("voice.m4a", b"ID3voice", "audio/mp4")},
            headers={"Authorization": f"Bearer {token}"},
        )

    assert text_resp.status_code == 201, text_resp.text
    assert upload_resp.status_code == 201, upload_resp.text

    for capture_id in (text_resp.json()["id"], upload_resp.json()["id"]):
        capture = await get_capture(database, capture_id)
        assert "status_message_id" not in capture.payload

    worker = CaptureWorker(database, CaptureProcessor(FakeAIRouter()), gateway=gateway)
    assert await worker.run_once() == text_resp.json()["id"]
    assert await worker.run_once() == upload_resp.json()["id"]
    assert gateway.edits == []

    assert (await get_capture(database, text_resp.json()["id"])).status == "done"
    assert (await get_capture(database, upload_resp.json()["id"])).status == "done"


@pytest.mark.asyncio
async def test_aiogram_gateway_ignores_harmless_edit_errors_and_reraises_others():
    gateway = AiogramGateway(BOT_TOKEN)
    method = EditMessageText(chat_id=OWNER_ID, message_id=1, text="hello")

    for exc in (
        TelegramBadRequest(method=method, message="Bad Request: message is not modified"),
        TelegramBadRequest(method=method, message="Bad Request: message to edit not found"),
        TelegramNotFound(method=method, message="Not Found: message not found"),
        TelegramForbiddenError(method=method, message="Forbidden: bot was blocked"),
    ):
        class StubBot:
            def __init__(self, error: Exception) -> None:
                self.error = error

            async def edit_message_text(self, **kwargs):
                raise self.error

        gateway.bot = StubBot(exc)
        assert await gateway.edit_message_text(OWNER_ID, 1, "hello") is False

    class UnexpectedStubBot:
        async def edit_message_text(self, **kwargs):
            raise RuntimeError("boom")

    gateway.bot = UnexpectedStubBot()
    with pytest.raises(RuntimeError, match="boom"):
        await gateway.edit_message_text(OWNER_ID, 1, "hello")


@pytest.mark.asyncio
async def test_status_updater_caps_edits_and_reserves_terminal_slot():
    gateway = FakeGateway()
    updater = CaptureStatusUpdater(gateway, OWNER_ID, 42, max_edits=4)
    assert await updater.update("Шаг 1") is True
    assert await updater.update("Шаг 1") is False  # deduplicated
    assert await updater.update("Шаг 2") is True
    assert await updater.update("Шаг 3") is True
    assert await updater.update("Шаг 4") is False  # reserved for terminal edit
    assert await updater.finish({"kind": "entry"}) is True
    assert len(gateway.edits) == 4
    assert gateway.edits[-1]["text"] == "Готово: заметка"
    assert all(e["message_id"] == 42 for e in gateway.edits)


def test_format_done_message_other_day():
    zone = ZoneInfo(DEFAULT_TIMEZONE)
    now = datetime(2026, 12, 25, 10, 0, tzinfo=zone)
    due = datetime(2026, 12, 26, 14, 30, tzinfo=zone)
    assert (
        format_done_message("task", "Купить подарок", due_at=due, now=now)
        == "Готово: задача «Купить подарок» · срок 26.12 14:30"
    )


@pytest.mark.asyncio
async def test_album_finalize_attaches_status_message_ids(database):
    from datetime import timedelta

    from sqlalchemy import select

    from app.bot.app import TelegramBotApp

    now = utc_now()
    gateway = FakeGateway()
    bot = TelegramBotApp(make_settings(), database, gateway=gateway, album_settle_seconds=1.0)
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(OWNER_ID, is_owner=True)
        owner_user_id = owner.id
    await bot.state.append_album_item(
        owner_user_id,
        "live-album",
        {"path": "data/uploads/a.jpg", "mime_type": "image/jpeg"},
        caption="чек & <фото>",
        settle_seconds=1.0,
        now=now,
    )
    await bot.state.append_album_item(
        owner_user_id,
        "live-album",
        {"path": "data/uploads/b.jpg", "mime_type": "image/jpeg"},
        settle_seconds=1.0,
        now=now,
    )
    assert await bot.finalize_due_albums(now=now + timedelta(seconds=5)) == 1
    assert len(gateway.messages) == 1
    assert gateway.messages[0]["text"] == "Запрос получен (2 фото): чек &amp; &lt;фото&gt;"
    async with session_scope(database) as session:
        capture = await session.scalar(select(Capture))
        assert capture is not None
        assert capture.payload["status_chat_id"] == OWNER_ID
        assert capture.payload["status_message_id"] == 1
