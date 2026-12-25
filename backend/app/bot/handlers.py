"""aiogram 3 handlers: commands and incoming media/text routing."""

import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from app.ai.types import AIConfigurationError, AIProviderError
from app.core.logging import mask_secrets
from app.core.net import SSRFError, async_validate_external_url
from app.db.engine import session_scope
from app.db.repositories import (
    CaptureRepository,
    DeviceRepository,
    UserRepository,
)
from app.services.today_summary import TodaySummaryService
from app.services.uploads import (
    ALLOWED_MIME,
    MAX_UPLOAD_BYTES,
    UploadError,
    normalize_mime,
    save_upload,
)
from app.services.video_platforms import is_supported_video_url
from app.services.weekly_review import WeeklyReviewService

from .formatting import bold, code, esc, format_duration

if TYPE_CHECKING:
    from app.bot.app import TelegramBotApp

URL_RE = re.compile(r"https?://[^\s<>\"'\x00]+", re.IGNORECASE)
TRAILING_PUNCTUATION = ".,!?;:)]}\"'»"
# The video platform whitelist lives in app.services.video_platforms and is
# shared with the captures API; do not redefine hosts here.


def extract_urls(text: str) -> list[str]:
    result: list[str] = []
    for match in URL_RE.findall(text or ""):
        url = match.rstrip(TRAILING_PUNCTUATION)
        if url and url not in result:
            result.append(url)
    return result


def is_video_url(url: str) -> bool:
    return is_supported_video_url(url)


async def _send(bot_app: "TelegramBotApp", chat_id: int, text: str, *, markup=None) -> None:
    await bot_app.gateway.send_message(chat_id, text, reply_markup=markup)


async def _owner_user(bot_app: "TelegramBotApp", message: Message):
    settings = bot_app.settings
    async with session_scope(bot_app.session_factory) as session:
        return await UserRepository(session).get_or_create(
            settings.owner_telegram_id,
            username=message.from_user.username if message.from_user else None,
            first_name=message.from_user.first_name if message.from_user else None,
            last_name=message.from_user.last_name if message.from_user else None,
            is_owner=True,
        )


async def _add_capture(
    bot_app: "TelegramBotApp", user_id: int, source: str, payload: dict
) -> None:
    async with session_scope(bot_app.session_factory) as session:
        await CaptureRepository(session).create(user_id, source, payload)


async def cmd_start(message: Message, bot_app: "TelegramBotApp") -> None:
    lines = [
        bold("Personal AI OS"),
        "Привет! Присылай текст, ссылку, фото, альбом или голос — всё попадёт в очередь.",
        "Команды: /help, /today, /device_add, /devices, /review.",
    ]
    markup = None
    base_url = bot_app.settings.public_base_url
    if base_url:
        parsed = urlsplit(base_url)
        if parsed.scheme == "https" and parsed.netloc:
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Открыть Mini App", web_app=WebAppInfo(url=base_url)
                        )
                    ]
                ]
            )
    await _send(bot_app, message.chat.id, "\n".join(lines), markup=markup)


async def cmd_help(message: Message, bot_app: "TelegramBotApp") -> None:
    text = "\n".join(
        [
            bold("Команды"),
            f"{code('/start')} — приветствие и Mini App",
            f"{code('/help')} — этот список",
            f"{code('/today')} — задачи, привычки и Screen Time на сегодня",
            f"{code('/device_add <название> [platform]')} — добавить устройство и получить токен",
            f"{code('/devices')} — список устройств",
            f"{code('/device_revoke <id>')} — отозвать токен устройства",
            f"{code('/review')} — еженедельный обзор",
            f"{code('/cancel')} — отменить запрос уточнения",
        ]
    )
    await _send(bot_app, message.chat.id, text)


async def cmd_today(message: Message, bot_app: "TelegramBotApp") -> None:
    user = await _owner_user(bot_app, message)
    async with session_scope(bot_app.session_factory) as session:
        summary = await TodaySummaryService(
            session, timezone=bot_app.settings.timezone, ai_router=None
        ).get_summary(user.id)
    screen = summary["screen_time"]
    screen_text = format_duration(screen["total_seconds"]) if screen["has_data"] else "данных нет"
    text = "\n".join(
        [
            bold(f"Сегодня ({bot_app.settings.timezone})"),
            f"Задачи: {summary['tasks_done']}/{summary['tasks_total']} выполнено "
            f"({summary['percent_done']}%)",
            f"Привычки: {summary['habits_done']}/{summary['habits_total']}",
            f"Screen Time: {screen_text}",
        ]
    )
    await _send(bot_app, message.chat.id, text)


async def cmd_device_add(message: Message, bot_app: "TelegramBotApp") -> None:
    parts = (message.text or "").split()
    if len(parts) < 2 or len(parts) > 3:
        await _send(
            bot_app, message.chat.id, f"Использование: {code('/device_add <название> [platform]')}"
        )
        return
    name = parts[1][:128]
    platform = parts[2][:32] if len(parts) == 3 else None
    user = await _owner_user(bot_app, message)
    async with session_scope(bot_app.session_factory) as session:
        repository = DeviceRepository(session)
        device = await repository.register(user.id, name, platform)
        token = await repository.issue_token(device)
        device_name = device.name
        device_platform = device.platform
    # The plaintext token is shown exactly once and is never written to logs.
    text = "\n".join(
        [
            f"{bold('Устройство добавлено')}: {esc(device_name)}",
            f"Платформа: {esc(device_platform or 'не указана')}",
            "Bearer-токен (покажу только сейчас, сохраните его):",
            code(token),
        ]
    )
    await _send(bot_app, message.chat.id, text)


async def cmd_devices(message: Message, bot_app: "TelegramBotApp") -> None:
    user = await _owner_user(bot_app, message)
    async with session_scope(bot_app.session_factory) as session:
        devices = await DeviceRepository(session).list_for_user(user.id)
    if not devices:
        await _send(
            bot_app,
            message.chat.id,
            "Устройств пока нет. Добавьте через /device_add <название> [platform].",
        )
        return
    zone = ZoneInfo(bot_app.settings.timezone)
    lines = [bold("Устройства")]
    for device in devices:
        status = "активно" if device.revoked_at is None else "отозвано"
        seen = (
            device.last_seen_at.astimezone(zone).strftime("%Y-%m-%d %H:%M")
            if device.last_seen_at
            else "никогда"
        )
        lines.append(
            f"• #{device.id} {bold(device.name)} ({esc(device.platform or 'без платформы')}) — "
            f"{esc(status)}, последний вход: {esc(seen)}"
        )
    await _send(bot_app, message.chat.id, "\n".join(lines))


async def cmd_device_revoke(message: Message, bot_app: "TelegramBotApp") -> None:
    parts = (message.text or "").split()
    device_id: int | None = None
    if len(parts) == 2:
        try:
            parsed = int(parts[1])
        except ValueError:
            parsed = None
        if parsed is not None and parsed > 0:
            device_id = parsed
    if device_id is None:
        await _send(
            bot_app, message.chat.id, f"Использование: {code('/device_revoke <id>')}"
        )
        return
    # _owner_user resolves the single owner (non-owners never reach this
    # handler thanks to OwnerOnlyMiddleware); revoke() additionally scopes
    # the lookup by user_id, so foreign ids simply look "not found".
    user = await _owner_user(bot_app, message)
    async with session_scope(bot_app.session_factory) as session:
        repository = DeviceRepository(session)
        device = await repository.get(device_id, user.id)
        if device is None:
            await _send(bot_app, message.chat.id, "Устройство не найдено.")
            return
        device_name = device.name
        revoked = await repository.revoke(device_id, user.id)
    if not revoked:
        await _send(bot_app, message.chat.id, "Устройство не найдено.")
        return
    await _send(
        bot_app,
        message.chat.id,
        f"Токен устройства {bold(esc(device_name))} отозван: "
        "запросы со старым токеном будут получать 401.",
    )


async def cmd_review(message: Message, bot_app: "TelegramBotApp") -> None:
    user = await _owner_user(bot_app, message)
    async with session_scope(bot_app.session_factory) as session:
        review = await WeeklyReviewService(
            session,
            timezone=bot_app.settings.timezone,
            ai_router=bot_app.ai_router,
            clock=bot_app.clock,
        ).build_review(user.id)
    await _send(
        bot_app,
        message.chat.id,
        f"{bold('Еженедельный обзор')} "
        f"({esc(review['week_start'].isoformat())} — {esc(review['week_end'].isoformat())})\n\n"
        f"{esc(review['summary'])}",
    )


async def cmd_cancel(message: Message, bot_app: "TelegramBotApp") -> None:
    user = await _owner_user(bot_app, message)
    if await bot_app.state.get_clarification(user.id, now=bot_app.clock()) is None:
        await _send(bot_app, message.chat.id, "Отменять нечего.")
        return
    await bot_app.state.clear_clarification(user.id)
    await _send(bot_app, message.chat.id, "Отменил.")


async def _handle_photo(bot_app: "TelegramBotApp", message: Message, user_id: int) -> bool:
    if not message.photo:
        return False
    largest = message.photo[-1]
    data, _ = await bot_app.gateway.download_file(
        largest.file_id, max_bytes=MAX_UPLOAD_BYTES["photo"]
    )
    stored = await save_upload("photo", "photo.jpg", "image/jpeg", data)
    item = {"path": str(stored.path), "mime_type": stored.mime_type}
    if message.media_group_id:
        await bot_app.state.append_album_item(
            user_id,
            message.media_group_id,
            item,
            caption=message.caption,
            settle_seconds=bot_app.album_settle_seconds,
            now=bot_app.clock(),
        )
        await bot_app.finalize_due_albums(now=bot_app.clock())
    else:
        caption = (message.caption or "").strip()
        await _add_capture(
            bot_app,
            user_id,
            "photo",
            {"images": [item], "caption": caption},
        )
        preview = f": {esc(caption[:120])}" if caption else ""
        await _send(bot_app, message.chat.id, f"Принял {bold('фото')} в очередь{preview}.")
    return True


async def _handle_audio(bot_app: "TelegramBotApp", message: Message, user_id: int) -> bool:
    media = message.voice or message.audio
    if media is None:
        return False
    mime = normalize_mime(getattr(media, "mime_type", None))
    if mime not in ALLOWED_MIME["voice"]:
        mime = "audio/ogg"
    extension = ALLOWED_MIME["voice"][mime]
    filename = f"voice{extension}"
    data, _ = await bot_app.gateway.download_file(
        media.file_id, max_bytes=MAX_UPLOAD_BYTES["voice"]
    )
    stored = await save_upload("voice", filename, mime, data)
    caption = (message.caption or "").strip()
    await _add_capture(
        bot_app,
        user_id,
        "voice",
        {
            "audio": {
                "path": str(stored.path),
                "mime_type": stored.mime_type,
                "filename": filename,
            },
            "caption": caption,
        },
    )
    preview = f": {esc(caption[:120])}" if caption else ""
    await _send(bot_app, message.chat.id, f"Принял {bold('голос')} в очередь{preview}.")
    return True


async def _handle_text(
    bot_app: "TelegramBotApp", message: Message, user_id: int, text: str
) -> None:
    clarification = await bot_app.state.get_clarification(user_id, now=bot_app.clock())
    if clarification is not None:
        if text.strip().lower() == "отмена":
            await bot_app.state.clear_clarification(user_id)
            await _send(bot_app, message.chat.id, "Отменил.")
            return
        await bot_app.state.clear_clarification(user_id)

    urls = extract_urls(text)
    if urls:
        video_url = next((url for url in urls if is_video_url(url)), None)
        if video_url:
            await _add_capture(bot_app, user_id, "video", {"url": video_url, "text": text})
            await _send(
                bot_app,
                message.chat.id,
                f"Принял {bold('видео-ссылку')} в очередь: {esc(video_url[:120])}.",
            )
            return
        try:
            safe_url = await async_validate_external_url(urls[0])
        except SSRFError as exc:
            await bot_app.state.set_clarification(
                user_id, str(exc), original=text, now=bot_app.clock()
            )
            await _send(
                bot_app,
                message.chat.id,
                f"Ссылка не прошла проверку безопасности: {esc(exc)}. "
                "Пришлите другую ссылку или /cancel.",
            )
            return
        await _add_capture(bot_app, user_id, "link", {"url": safe_url, "text": text})
        await _send(
            bot_app,
            message.chat.id,
            f"Принял {bold('ссылку')} в очередь: {esc(safe_url[:120])}.",
        )
        return

    await _add_capture(bot_app, user_id, "text", {"text": text})
    await _send(
        bot_app,
        message.chat.id,
        f"Принял {bold('текст')} в очередь: {esc(text[:120])}.",
    )


async def handle_content(message: Message, bot_app: "TelegramBotApp") -> None:
    user = await _owner_user(bot_app, message)
    try:
        handled = await _handle_photo(bot_app, message, user.id)
        if not handled:
            handled = await _handle_audio(bot_app, message, user.id)
        if not handled:
            text = (message.text or message.caption or "").strip()
            if text:
                await _handle_text(bot_app, message, user.id, text)
    except UploadError as exc:
        await _send(bot_app, message.chat.id, f"Не удалось принять файл: {esc(exc)}")
    except (AIConfigurationError, AIProviderError) as exc:
        await _send(bot_app, message.chat.id, f"Ошибка обработки: {esc(mask_secrets(str(exc)))}")


def create_router() -> Router:
    """Build a fresh aiogram router (each bot app owns its own Dispatcher)."""
    router = Router()
    router.message(Command("start"))(cmd_start)
    router.message(Command("help"))(cmd_help)
    router.message(Command("today"))(cmd_today)
    router.message(Command("device_add"))(cmd_device_add)
    router.message(Command("devices"))(cmd_devices)
    router.message(Command("device_revoke"))(cmd_device_revoke)
    router.message(Command("review"))(cmd_review)
    router.message(Command("cancel"))(cmd_cancel)
    router.message(F.photo | F.voice | F.audio | F.text | F.caption)(handle_content)
    return router
