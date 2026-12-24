"""Маршрутизация видео-ссылок из Telegram-бота.

Видео-ссылки (TikTok, YouTube и т.п.) должны регистрироваться через
CaptureProcessingService с source="video" и идти в видео-пайплайн, а не
в общий разбор ссылок InboxService.process_url. Обычные ссылки — по-прежнему
через InboxService.process_url.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

import app.config
from app.core.time import utcnow
from app.db.engine import close_db, get_session_factory, init_db
from app.db.models import Capture, CaptureSource, CaptureStatus
from app.db.repositories.captures import CaptureEntityLinkRepository
from app.db.repositories.users import UserRepository
from app.services.capture_processing import CaptureProcessingService
from app.bot.handlers.messages import handle_entities

TEST_USER_ID = 9501


class FakeMessage:
    def __init__(self, user_id: int, text: str = ""):
        self.from_user = SimpleNamespace(id=user_id)
        self.text = text
        self.message_id = 21
        self.replies: list[str] = []

    async def reply(self, text: str, reply_markup=None):
        self.replies.append(text)


@pytest.fixture
async def bot_video_db_env(tmp_path):
    settings = app.config.get_settings()
    original_db = settings.DATABASE_PATH

    settings.DATABASE_PATH = tmp_path / "bot_video.db"

    await init_db()
    factory = get_session_factory()
    async with factory() as session:
        user = await UserRepository(session).get_or_create_user(TEST_USER_ID, timezone="Europe/Chisinau")

    yield {"factory": factory, "user_id": user.id}

    await close_db()
    settings.DATABASE_PATH = original_db


class TestHandleEntitiesVideoRouting:
    @pytest.mark.asyncio
    async def test_tiktok_url_registers_video_capture_skips_process_url(self, bot_video_db_env):
        factory = bot_video_db_env["factory"]
        user_id = bot_video_db_env["user_id"]
        url = "https://vm.tiktok.com/ZMJabc/"
        message = FakeMessage(user_id=user_id, text=url)
        entities = [SimpleNamespace(type="url", url=url)]

        detected = (url, "tiktok")

        with patch("app.bot.handlers.messages.detect_video_url", return_value=detected) as dv, \
             patch("app.bot.handlers.messages.InboxService") as inbox_cls:
            await handle_entities(message, entities)

        # Видео-детекция отработала, общий разбор ссылок не вызван.
        dv.assert_called_once_with(url)
        inbox_cls.assert_not_called()

        # Capture зарегистрирован в видео-пайплайне.
        async with factory() as session:
            cap = (
                await session.execute(
                    select(Capture).where(
                        Capture.user_id == user_id,
                        Capture.source == CaptureSource.VIDEO.value,
                    )
                )
            ).scalar_one_or_none()
        assert cap is not None
        assert cap.video_url == url
        assert cap.video_platform == "tiktok"
        assert cap.video_external_id is None  # vm.tiktok short link has no /video/<id>
        assert cap.status == CaptureStatus.PENDING.value
        assert cap.text_content is None
        assert cap.retry_count == 0

        # Пользователю отправлено подтверждение приёма.
        assert len(message.replies) == 1
        assert "🎬 Видео принято" in message.replies[0]

    @pytest.mark.asyncio
    async def test_regular_url_still_uses_inbox_service(self, bot_video_db_env):
        factory = bot_video_db_env["factory"]
        user_id = bot_video_db_env["user_id"]
        url = "https://example.com/page"
        message = FakeMessage(user_id=user_id, text=url)
        entities = [SimpleNamespace(type="url", url=url)]

        with patch("app.bot.handlers.messages.detect_video_url", return_value=None) as dv, \
             patch("app.bot.handlers.messages.InboxService") as inbox_cls:
            inbox_instance = inbox_cls.return_value
            inbox_instance.process_url = AsyncMock(
                return_value=SimpleNamespace(intent="create_entry", entities={"entry_id": 5})
            )
            await handle_entities(message, entities)

        dv.assert_called_once_with(url)
        inbox_instance.process_url.assert_awaited_once_with(
            user_id, url, telegram_message_id=message.message_id
        )


class TestHandleEntitiesVideoDedup:
    """Повторная отправка той же видео-ссылки не падает и не создаёт дубль."""

    def _make_capture(self, session, user_id, status, video_url, retry_count=0):
        cap = Capture(
            user_id=user_id,
            uuid="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            source=CaptureSource.VIDEO.value,
            status=status,
            captured_at=utcnow(),
            video_url=video_url,
            video_platform="youtube",
            video_external_id="dQw4w9WgXcQ",
            retry_count=retry_count,
            error_message="some error" if status == CaptureStatus.FAILED.value else None,
        )
        session.add(cap)
        return cap

    @pytest.mark.asyncio
    async def test_resend_completed_replies_already_processed(self, bot_video_db_env):
        factory = bot_video_db_env["factory"]
        user_id = bot_video_db_env["user_id"]
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        message = FakeMessage(user_id=user_id, text=url)
        entities = [SimpleNamespace(type="url", url=url)]

        async with factory() as session:
            cap = self._make_capture(session, user_id, CaptureStatus.COMPLETED.value, url)
            await session.commit()
            await session.refresh(cap)
            # Link to an entry card.
            from app.db.models import CaptureEntityLink

            session.add(
                CaptureEntityLink(
                    capture_id=cap.id,
                    entity_type="entry",
                    entity_id=42,
                    confidence=0.9,
                )
            )
            await session.commit()

        detected = (url, "youtube")
        with patch("app.bot.handlers.messages.detect_video_url", return_value=detected):
            await handle_entities(message, entities)

        # Нет падения, ответ — уже обработано с id карточки.
        assert len(message.replies) == 1
        assert "🔁 Это видео уже есть в карточке #42" in message.replies[0]

        # Дубль не создан: всё ещё одна capture с таким video_url.
        async with factory() as session:
            count = (
                await session.execute(
                    select(Capture).where(Capture.video_url == url)
                )
            ).scalars().all()
        assert len(count) == 1

    @pytest.mark.asyncio
    async def test_resend_video_retrying_resets_to_pending(self, bot_video_db_env):
        """video_retrying — сброс в pending, ответ «принято»."""
        factory = bot_video_db_env["factory"]
        user_id = bot_video_db_env["user_id"]
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        message = FakeMessage(user_id=user_id, text=url)
        entities = [SimpleNamespace(type="url", url=url)]

        async with factory() as session:
            cap = self._make_capture(session, user_id, CaptureStatus.VIDEO_RETRYING.value, url, retry_count=2)
            cap.error_message = "some old error"
            await session.commit()
            cap_id = cap.id

        detected = (url, "youtube")
        with patch("app.bot.handlers.messages.detect_video_url", return_value=detected):
            await handle_entities(message, entities)

        assert len(message.replies) == 1
        assert "🎬 Видео принято, обрабатываю" in message.replies[0]

        # Capture сброшен в pending, retry_count обнулён.
        async with factory() as session:
            cap = await session.get(Capture, cap_id)
            assert cap.status == CaptureStatus.PENDING.value
            assert cap.retry_count == 0
            assert cap.error_message is None
            assert cap.processing_started_at is None
            assert cap.processing_completed_at is None

    @pytest.mark.asyncio
    async def test_resend_pending_resets_to_pending(self, bot_video_db_env):
        """pending — сброс в pending, ответ «принято»."""
        factory = bot_video_db_env["factory"]
        user_id = bot_video_db_env["user_id"]
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        message = FakeMessage(user_id=user_id, text=url)
        entities = [SimpleNamespace(type="url", url=url)]

        async with factory() as session:
            cap = self._make_capture(session, user_id, CaptureStatus.PENDING.value, url, retry_count=1)
            cap.error_message = "old error"
            await session.commit()
            cap_id = cap.id

        detected = (url, "youtube")
        with patch("app.bot.handlers.messages.detect_video_url", return_value=detected):
            await handle_entities(message, entities)

        assert len(message.replies) == 1
        assert "🎬 Видео принято, обрабатываю" in message.replies[0]

        async with factory() as session:
            cap = await session.get(Capture, cap_id)
            assert cap.status == CaptureStatus.PENDING.value
            assert cap.retry_count == 0
            assert cap.error_message is None

    @pytest.mark.asyncio
    async def test_resend_failed_resets_to_pending(self, bot_video_db_env):
        factory = bot_video_db_env["factory"]
        user_id = bot_video_db_env["user_id"]
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        message = FakeMessage(user_id=user_id, text=url)
        entities = [SimpleNamespace(type="url", url=url)]

        async with factory() as session:
            cap = self._make_capture(
                session, user_id, CaptureStatus.FAILED.value, url, retry_count=3
            )
            await session.commit()
            cap_id = cap.id

        detected = (url, "youtube")
        with patch("app.bot.handlers.messages.detect_video_url", return_value=detected):
            await handle_entities(message, entities)

        assert len(message.replies) == 1
        assert "🎬 Видео принято, обрабатываю" in message.replies[0]

        # Capture сброшен в pending, retry_count обнулён.
        async with factory() as session:
            cap = await session.get(Capture, cap_id)
            assert cap.status == CaptureStatus.PENDING.value
            assert cap.retry_count == 0
            assert cap.error_message is None
            assert cap.processing_started_at is None
            assert cap.processing_completed_at is None


class TestRegisterCaptureVideoDedup:
    """register_capture идемпотентен по video_url."""

    @pytest.mark.asyncio
    async def test_same_video_url_returns_existing_is_new_false(self, bot_video_db_env):
        factory = bot_video_db_env["factory"]
        user_id = bot_video_db_env["user_id"]
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

        async with factory() as session:
            service = CaptureProcessingService(session)
            cap1, is_new1 = await service.register_capture(
                user_id=user_id,
                capture_uuid="11111111-1111-1111-1111-111111111111",
                source=CaptureSource.VIDEO.value,
                captured_at=utcnow(),
                text_content=None,
                video_url=url,
                video_platform="youtube",
                video_external_id="dQw4w9WgXcQ",
            )
            await session.commit()

        assert is_new1 is True

        # Новый UUID, тот же URL → должен вернуть существующую capture.
        async with factory() as session:
            service = CaptureProcessingService(session)
            cap2, is_new2 = await service.register_capture(
                user_id=user_id,
                capture_uuid="22222222-2222-2222-2222-222222222222",
                source=CaptureSource.VIDEO.value,
                captured_at=utcnow(),
                text_content=None,
                video_url=url,
                video_platform="youtube",
                video_external_id="dQw4w9WgXcQ",
            )
            await session.commit()

        assert is_new2 is False
        assert cap2.id == cap1.id
        assert cap2.uuid == cap1.uuid  # тот же объект
