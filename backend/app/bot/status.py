"""Single live Telegram status message edited in place during capture processing."""

import logging
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.logging import mask_secrets
from app.core.time import DEFAULT_TIMEZONE, to_utc, utc_now

from .formatting import esc

logger = logging.getLogger(__name__)

STATUS_RECEIVED = "Запрос получен"
STATUS_TRANSCRIBING = "Идёт транскрибация…"
STATUS_ANALYZING_PHOTO = "Анализирую фото…"
STATUS_CREATING_CARD = "Создаю карточку…"
STATUS_PROCESSING_LINK = "Обрабатываю ссылку…"
STATUS_PROCESSING_VIDEO = "Обрабатываю видео…"

MAX_STATUS_EDITS = 4
_PREVIEW_LIMIT = 120
_TITLE_LIMIT = 100
_ERROR_LIMIT = 140

_KIND_LABELS = {
    "task": "задача",
    "entry": "заметка",
    "habit": "привычка",
    "movie": "фильм",
    "product": "товар",
    "video": "видео",
}


def _one_line(value: str, limit: int) -> str:
    collapsed = " ".join(value.split())
    if len(collapsed) <= limit:
        return collapsed
    return f"{collapsed[: limit - 1].rstrip()}…"


def format_received_message(
    source: str,
    *,
    preview: str | None = None,
    count: int | None = None,
) -> str:
    """Build the initial status message sent once when a Capture is created."""
    label = STATUS_RECEIVED
    if source == "photo" and count and count > 1:
        label = f"{STATUS_RECEIVED} ({count} фото)"
    cleaned = _one_line(preview, _PREVIEW_LIMIT) if preview else ""
    if cleaned:
        return f"{label}: {esc(cleaned)}"
    return label


def _format_due(due_at: datetime, *, timezone: str, now: datetime | None = None) -> str:
    zone = ZoneInfo(timezone)
    local_due = to_utc(due_at).astimezone(zone)
    local_now = to_utc(now or utc_now()).astimezone(zone)
    if local_due.date() == local_now.date():
        return f"срок {local_due.strftime('%H:%M')}"
    return f"срок {local_due.strftime('%d.%m %H:%M')}"


def format_done_message(
    kind: str,
    title: str | None = None,
    *,
    due_at: datetime | None = None,
    timezone: str = DEFAULT_TIMEZONE,
    now: datetime | None = None,
) -> str:
    label = _KIND_LABELS.get(kind, "заметка")
    cleaned = _one_line(title, _TITLE_LIMIT) if title else ""
    parts = [f"Готово: {label}"]
    if cleaned:
        parts[0] = f"Готово: {label} «{esc(cleaned)}»"
    if kind == "task" and due_at is not None:
        parts.append(esc(_format_due(due_at, timezone=timezone, now=now)))
    return " · ".join(parts)


def format_error_message(error: Exception | str) -> str:
    raw = mask_secrets(str(error)).strip()
    name = type(error).__name__ if isinstance(error, Exception) else ""
    lowered = raw.lower()
    if not raw:
        short = "не удалось обработать запрос"
    elif name == "SSRFError" or "unsafe" in lowered or "not allowed" in lowered:
        short = "ссылка не прошла проверку безопасности"
    elif name == "CapturePathError" or "outside allowed" in lowered:
        short = "файл недоступен для обработки"
    elif "unsupported video platform" in lowered:
        short = "эта видео-платформа не поддерживается"
    elif name == "AIConfigurationError":
        short = "ИИ-провайдер не настроен"
    elif name == "AIProviderError":
        short = "ошибка ИИ-сервиса, попробуйте позже"
    else:
        short = _one_line(raw, _ERROR_LIMIT)
    return f"Ошибка: {esc(short)}"


def status_fields(ids: tuple[int, int] | None) -> dict[str, int]:
    """Return payload keys for an existing status message, or an empty dict."""
    if ids is None:
        return {}
    chat_id, message_id = ids
    return {"status_chat_id": chat_id, "status_message_id": message_id}


async def send_initial_status(
    gateway: Any | None,
    chat_id: int | None,
    source: str,
    *,
    preview: str | None = None,
    count: int | None = None,
) -> tuple[int, int] | None:
    """Send the single live status message once; never raises on Telegram failure."""
    if gateway is None or chat_id is None:
        return None
    text = format_received_message(source, preview=preview, count=count)
    try:
        message_id = await gateway.send_message(chat_id, text)
    except Exception as exc:
        logger.warning("Could not send initial status message: %s", mask_secrets(str(exc)))
        return None
    if isinstance(message_id, int):
        return chat_id, message_id
    return None


class CaptureStatusUpdater:
    """Edits a single Telegram status message across all stages of a capture."""

    def __init__(
        self,
        gateway: Any | None,
        chat_id: int | None,
        message_id: int | None,
        *,
        timezone: str = DEFAULT_TIMEZONE,
        max_edits: int = MAX_STATUS_EDITS,
    ) -> None:
        self.gateway = gateway
        self.chat_id = chat_id
        self.message_id = message_id
        self.timezone = timezone
        self.max_edits = max(1, max_edits)
        self._edits = 0
        self._last_text: str | None = None
        self.final_text: str | None = None

    @property
    def active(self) -> bool:
        return (
            self.gateway is not None
            and isinstance(self.chat_id, int)
            and isinstance(self.message_id, int)
        )

    async def _edit(self, text: str, *, terminal: bool = False) -> bool:
        if not self.active or not text:
            return False
        if text == self._last_text:
            return False
        # Reserve the last edit slot for the terminal done/error update.
        limit = self.max_edits if terminal else max(0, self.max_edits - 1)
        if self._edits >= limit:
            logger.debug("Skipping status edit: cap reached (%s)", self.max_edits)
            return False
        try:
            edited = await self.gateway.edit_message_text(self.chat_id, self.message_id, text)
        except Exception as exc:
            logger.warning("Telegram status edit skipped: %s", mask_secrets(str(exc)))
            return False
        self._edits += 1
        self._last_text = text
        return bool(edited)

    async def update(self, text: str) -> bool:
        return await self._edit(text, terminal=False)

    def set_result(
        self,
        *,
        kind: str,
        title: str | None = None,
        due_at: datetime | None = None,
    ) -> None:
        self.final_text = format_done_message(
            kind, title, due_at=due_at, timezone=self.timezone
        )

    async def finish(self, result: dict | None = None) -> bool:
        text = self.final_text
        if not text:
            kind = "entry"
            if isinstance(result, dict) and isinstance(result.get("kind"), str):
                kind = result["kind"]
            text = format_done_message(kind, timezone=self.timezone)
        return await self._edit(text, terminal=True)

    async def fail(self, error: Exception | str) -> bool:
        return await self._edit(format_error_message(error), terminal=True)


def status_updater_from_payload(
    gateway: Any | None,
    payload: dict | None,
    *,
    timezone: str = DEFAULT_TIMEZONE,
) -> CaptureStatusUpdater:
    data = payload if isinstance(payload, dict) else {}
    chat_id = data.get("status_chat_id")
    message_id = data.get("status_message_id")
    if not isinstance(chat_id, int) or isinstance(chat_id, bool):
        chat_id = None
    if not isinstance(message_id, int) or isinstance(message_id, bool):
        message_id = None
    return CaptureStatusUpdater(gateway, chat_id, message_id, timezone=timezone)
