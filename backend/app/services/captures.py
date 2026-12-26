"""Capture processing shared by the atomic workers."""

import asyncio
import base64
import json
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import (
    AIConfigurationError,
    AIProviderError,
    AIResponse,
    AIRole,
    AIRouter,
    ImageInput,
)
from app.bot.status import (
    STATUS_ANALYZING_PHOTO,
    STATUS_CREATING_CARD,
    STATUS_PROCESSING_LINK,
    STATUS_PROCESSING_VIDEO,
    STATUS_TRANSCRIBING,
    CaptureStatusUpdater,
)
from app.core.logging import mask_secrets
from app.core.net import async_validate_external_url
from app.core.paths import async_validate_capture_path
from app.core.time import DEFAULT_TIMEZONE, to_utc, utc_now
from app.db.models import Capture, Entry
from app.db.repositories import EntryRepository, HabitRepository, TaskRepository
from app.services.entries import EntryService
from app.services.video import (
    VideoEnrichment,
    VideoPipeline,
    _strip_bare_url,
    ensure_supported_video_platform,
)

logger = logging.getLogger(__name__)

CLASSIFICATION_PROMPT = (
    "Классифицируй ввод пользователя. Верни только JSON с полями "
    "kind, title, summary, due_at, due_source. "
    "kind: entry, task, habit, movie или product. "
    "due_at — конкретный срок в ISO 8601 с часовым поясом Europe/Chisinau "
    "(текущее время указано ниже) или null. "
    "due_source: 'explicit', если пользователь сам назвал точную дату или время; "
    "'ai', если срок понятен из срочности текста (например 'сегодня', 'завтра', "
    "'срочно', 'до вечера', 'на этой неделе' при понятном сроке) и ты вычислил due_at; "
    "null, если due_at равен null. "
    "Если понятной срочности нет, due_at должен быть null и задача уйдёт в список "
    "'Чем заняться'. Особенно не ставь срок для просьб вида 'почитать позже', "
    "'посмотреть позже', 'когда-нибудь' и похожих без даты: для них due_at всегда null. "
    "Не выдумывай факты и не придумывай срок, которого нет в тексте."
)


def _classification_request(text: str) -> str:
    from zoneinfo import ZoneInfo

    now_local = utc_now().astimezone(ZoneInfo(DEFAULT_TIMEZONE))
    return (
        f"{CLASSIFICATION_PROMPT}\n"
        f"Текущее время ({DEFAULT_TIMEZONE}): {now_local.isoformat()}\n\n"
        f"Ввод: {text}"
    )


def _combine_text(*values: object) -> str:
    parts: list[str] = []
    for value in values:
        if isinstance(value, str):
            value = value.strip()
            if value and value not in parts:
                parts.append(value)
    return "\n\n".join(parts)


def _payload_text(payload: dict) -> str:
    return _combine_text(
        *(
            payload.get(key)
            for key in ("caption", "text", "content", "transcript", "description", "summary")
        )
    )


def _looks_like_path(value: str) -> bool:
    return value.startswith(("/", "./", "../", "data/"))


def _title(text: str, source: str, url: str | None = None) -> str:
    if text:
        return text.splitlines()[0][:120]
    if url:
        return urlsplit(url).hostname or url[:120]
    return {"photo": "Фото", "voice": "Голос", "video": "Видео", "link": "Ссылка"}.get(
        source, "Запись"
    )


def _decode_bytes(value: object) -> bytes | None:
    if isinstance(value, bytes):
        return value
    if isinstance(value, str) and value:
        try:
            return base64.b64decode(value, validate=True)
        except (ValueError, TypeError):
            return None
    if isinstance(value, dict):
        data = value.get("data") or value.get("base64")
        if isinstance(data, str):
            return _decode_bytes(data)
    return None


async def _read_file(path: str | Path) -> bytes:
    safe_path = await async_validate_capture_path(path)
    return await asyncio.to_thread(safe_path.read_bytes)


async def _audio_bytes(payload: dict, *, read: bool = True) -> tuple[bytes | None, str, str]:
    audio = payload.get("audio")
    if isinstance(audio, dict):
        filename = str(audio.get("filename") or "audio.ogg")
        mime_type = str(audio.get("mime_type") or "audio/ogg")
        path = audio.get("path") or audio.get("file_path")
        if path:
            if not read:
                await async_validate_capture_path(str(path))
                return None, filename, mime_type
            return await _read_file(str(path)), filename, mime_type
        return _decode_bytes(audio), filename, mime_type
    path = payload.get("audio_path") or payload.get("file_path") or payload.get("path")
    if audio is None and path:
        if not read:
            await async_validate_capture_path(str(path))
            return None, "audio.ogg", "audio/ogg"
        return await _read_file(str(path)), "audio.ogg", "audio/ogg"
    if isinstance(audio, str) and _looks_like_path(audio):
        if not read:
            await async_validate_capture_path(audio)
            return None, "audio.ogg", "audio/ogg"
        return await _read_file(audio), "audio.ogg", "audio/ogg"
    return _decode_bytes(audio), "audio.ogg", "audio/ogg"


async def _images(payload: dict, *, read: bool = True) -> list[ImageInput]:
    values = payload.get("images") or payload.get("image") or []
    if not values:
        path = payload.get("image_path") or payload.get("file_path") or payload.get("path")
        if path:
            values = [{"path": str(path)}]
    if not isinstance(values, list):
        values = [values]
    result: list[ImageInput] = []
    for value in values:
        if isinstance(value, ImageInput):
            result.append(value)
        elif isinstance(value, dict):
            path = value.get("path") or value.get("file_path")
            if path:
                if not read:
                    await async_validate_capture_path(str(path))
                    continue
                data = await _read_file(str(path))
                result.append(ImageInput(data=data, mime_type=value.get("mime_type", "image/jpeg")))
            else:
                data = _decode_bytes(value)
                if data:
                    result.append(
                        ImageInput(data=data, mime_type=value.get("mime_type", "image/jpeg"))
                    )
                elif "url" in value:
                    url = value["url"]
                    await async_validate_external_url(url if isinstance(url, str) else None)
                    result.append(
                        ImageInput(url=str(url), mime_type=value.get("mime_type", "image/jpeg"))
                    )
        elif isinstance(value, bytes):
            result.append(ImageInput(data=value))
        elif isinstance(value, str) and value.startswith(("http://", "https://")):
            await async_validate_external_url(value)
            result.append(ImageInput(url=value))
        elif isinstance(value, str) and _looks_like_path(value):
            if not read:
                await async_validate_capture_path(value)
                continue
            result.append(ImageInput(data=await _read_file(value)))
        elif isinstance(value, str):
            data = _decode_bytes(value)
            if data:
                result.append(ImageInput(data=data))
    return result


def _classification(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    try:
        value = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _due_at(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return to_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None

async def parse_due_at_from_text(
    router: "AIRouter | None", text: str
) -> datetime | None:
    """Best-effort AI parse of a deadline from free-form text.

    Reuses the exact classification prompt and parsing helpers the async
    capture worker uses, so the tasks API and the workers never diverge.
    Returns a UTC-aware datetime when the text clearly contains a deadline,
    otherwise None. Never raises on AI/config problems: callers simply
    store the task without a deadline.
    """
    cleaned = (text or "").strip()
    if router is None or not cleaned:
        return None
    try:
        response = await router.text(_classification_request(cleaned))
        classification = _classification(response.text)
        return _due_at(classification.get("due_at"))
    except (AIConfigurationError, AIProviderError) as exc:
        logger.warning("Task due-date parse unavailable: %s", mask_secrets(str(exc)))
        return None


def _record_ai(steps: dict, role: AIRole, response: AIResponse) -> None:
    provider = getattr(response, "provider", None)
    model = getattr(response, "model", None)
    steps[role.value] = {
        "provider": provider if isinstance(provider, str) else None,
        "model": model if isinstance(model, str) else None,
    }


def _record_ai_error(
    steps: dict, errors: dict, role: AIRole, exc: AIConfigurationError, router: AIRouter
) -> None:
    message = mask_secrets(str(exc))
    settings = getattr(router, "settings", None)
    provider = getattr(settings, f"ai_{role.value}_provider", None)
    model = getattr(settings, f"ai_{role.value}_model", None)
    provider = provider if isinstance(provider, str) else None
    model = model if isinstance(model, str) else None
    errors[role.value] = {
        "type": type(exc).__name__,
        "message": message,
        "provider": provider,
        "model": model,
    }
    steps[role.value] = {"provider": provider, "model": model, "status": "unavailable"}
    logger.warning("Capture AI step unavailable: %s (%s)", role.value, message)


def _ai_metadata(steps: dict, errors: dict) -> dict:
    first = next((step for step in steps.values() if step.get("provider")), {})
    metadata = {
        "ai_steps": steps,
        "ai_providers": {role: step["provider"] for role, step in steps.items()},
        "ai_models": {role: step["model"] for role, step in steps.items()},
        "ai_provider": first.get("provider"),
        "ai_model": first.get("model"),
    }
    for role, step in steps.items():
        metadata[f"{role}_provider"] = step["provider"]
        metadata[f"{role}_model"] = step["model"]
    if errors:
        metadata["ai_errors"] = errors
    return metadata


class CaptureProcessor:
    def __init__(self, router: AIRouter | None = None, *, tmdb: object | None = None) -> None:
        self.router = router
        self.tmdb = tmdb

    async def process(
        self,
        capture: Capture,
        session: AsyncSession,
        *,
        status: CaptureStatusUpdater | None = None,
    ) -> dict:
        if capture.source == "video":
            raise ValueError("Video captures must use the video worker")
        payload = capture.payload or {}
        text = _payload_text(payload)
        url = payload.get("url") if isinstance(payload.get("url"), str) else None
        if capture.source == "link" or url:
            if status is not None and capture.source == "link":
                await status.update(STATUS_PROCESSING_LINK)
            await async_validate_external_url(url)
        ai_steps: dict = {}
        ai_errors: dict = {}
        if capture.source == "voice":
            audio, filename, mime_type = await _audio_bytes(payload, read=self.router is not None)
            if self.router and audio:
                if status is not None:
                    await status.update(STATUS_TRANSCRIBING)
                try:
                    response = await self.router.audio(
                        audio, audio_filename=filename, audio_mime_type=mime_type
                    )
                    _record_ai(ai_steps, AIRole.audio, response)
                    text = _combine_text(text, response.text)
                except AIConfigurationError as exc:
                    _record_ai_error(ai_steps, ai_errors, AIRole.audio, exc, self.router)
        if capture.source == "photo":
            images = await _images(payload, read=self.router is not None)
            if self.router and images:
                if status is not None:
                    await status.update(STATUS_ANALYZING_PHOTO)
                try:
                    response = await self.router.vision(
                        "Опиши фото по фактам, без выдуманных деталей.", images
                    )
                    _record_ai(ai_steps, AIRole.vision, response)
                    text = _combine_text(text, response.text)
                except AIConfigurationError as exc:
                    _record_ai_error(ai_steps, ai_errors, AIRole.vision, exc, self.router)
        if status is not None and capture.source != "link":
            await status.update(STATUS_CREATING_CARD)
        classification: dict = {}
        if self.router and text:
            try:
                response = await self.router.text(_classification_request(text))
                _record_ai(ai_steps, AIRole.text, response)
                classification = _classification(response.text)
            except AIConfigurationError as exc:
                _record_ai_error(ai_steps, ai_errors, AIRole.text, exc, self.router)
        kind = (
            classification.get("kind") if isinstance(classification.get("kind"), str) else "entry"
        )
        if kind not in {"entry", "task", "habit", "movie", "product"}:
            kind = "entry"
        title = (
            classification.get("title")
            if isinstance(classification.get("title"), str)
            else _title(text, capture.source, url)
        )
        summary = (
            classification.get("summary") if isinstance(classification.get("summary"), str) else ""
        )
        metadata = {
            "capture_id": capture.id,
            "source": capture.source,
            **_ai_metadata(ai_steps, ai_errors),
        }
        if kind == "task":
            classified_due_at = _due_at(classification.get("due_at"))
            payload_due_at = _due_at(payload.get("due_at"))
            due_at = classified_due_at or payload_due_at
            classified_source = classification.get("due_source")
            if due_at and classified_due_at and classified_source in {
                "explicit",
                "ai",
                "manual",
            }:
                due_source = classified_source
            elif due_at and classified_due_at:
                due_source = "ai"
            elif due_at:
                due_source = "explicit"
            else:
                due_source = "manual"
            task = await TaskRepository(session).create(
                capture.user_id,
                title,
                description=text or summary,
                due_at=due_at,
                due_source=due_source,
            )
            if status is not None:
                status.set_result(kind="task", title=title, due_at=due_at)
            return {"kind": kind, "task_id": task.id, **metadata}
        if kind == "habit":
            habit = await HabitRepository(session).create(capture.user_id, title, summary or None)
            if status is not None:
                status.set_result(kind="habit", title=title)
            return {"kind": kind, "habit_id": habit.id, **metadata}
        entry = await EntryRepository(session).create(
            capture.user_id,
            title=title,
            content=text,
            summary=summary,
            source=capture.source,
            kind=kind,
            url=url,
            capture_id=capture.id,
            metadata_json=metadata,
        )
        if kind == "movie" and self.tmdb is not None:
            try:
                tmdb_status, _ = await EntryService(session).enrich_movie(entry, self.tmdb)
            except Exception as exc:  # TMDB is optional: never lose the card
                logger.warning("Movie auto-enrichment skipped: %s", mask_secrets(str(exc)))
            else:
                metadata["tmdb_status"] = tmdb_status
        if status is not None:
            status.set_result(kind=kind, title=title)
        return {"kind": kind, "entry_id": entry.id, **metadata}


class VideoCaptureProcessor:
    """Video/TikTok card builder: cloud AI only, temp files always cleaned."""

    def __init__(
        self,
        router: AIRouter | None = None,
        *,
        settings: object | None = None,
        temp_dir: str | Path | None = None,
        downloader: object | None = None,
        http_client: object | None = None,
    ) -> None:
        self.router = router
        self.settings = settings
        self.temp_dir = temp_dir
        self.downloader = downloader
        self.http_client = http_client

    def pipeline(self) -> VideoPipeline:
        return VideoPipeline(
            self.router,
            downloader=self.downloader,
            temp_dir=self.temp_dir,
            http_client=self.http_client,
            frame_scan_enabled=bool(getattr(self.settings, "video_frame_scan_enabled", False)),
            comments_enabled=bool(getattr(self.settings, "video_comments_enabled", False)),
            ytdlp_cookies_file=str(getattr(self.settings, "ytdlp_cookies_file", "") or ""),
        )

    async def _save_entry(
        self, capture: Capture, session: AsyncSession, payload: dict, values: dict
    ) -> Entry:
        repository = EntryRepository(session)
        existing_id: int | None = None
        result = payload.get("result")
        if isinstance(result, dict) and isinstance(result.get("entry_id"), int):
            existing_id = result["entry_id"]
        if existing_id is not None:
            entry = await repository.get(existing_id, capture.user_id)
            if entry is not None:
                for name, value in values.items():
                    setattr(entry, name, value)
                await session.flush()
                return entry
        return await repository.create(capture.user_id, capture_id=capture.id, **values)

    async def process(
        self,
        capture: Capture,
        session: AsyncSession,
        *,
        status: CaptureStatusUpdater | None = None,
    ) -> dict:
        if capture.source != "video":
            raise ValueError("Non-video capture passed to the video worker")
        payload = capture.payload or {}
        url = payload.get("url") if isinstance(payload.get("url"), str) else None
        file_path = payload.get("file_path") if isinstance(payload.get("file_path"), str) else None
        safe_path = await async_validate_capture_path(file_path) if file_path else None
        file_size: int | None = None
        if url:
            # Whitelist gate before any network/DNS work: legacy captures
            # with unsupported platform URLs fail here and the worker
            # marks them failed without downloading anything.
            ensure_supported_video_platform(url)
            await async_validate_external_url(url)
        elif safe_path:
            stat = await asyncio.to_thread(safe_path.stat)
            file_size = stat.st_size
            if not file_size:
                raise ValueError("Video file is empty")
        else:
            await async_validate_external_url(None)
        if status is not None:
            await status.update(STATUS_PROCESSING_VIDEO)
        text = _payload_text(payload)
        title_hint = payload.get("title") if isinstance(payload.get("title"), str) else ""
        if url:
            enrichment = await self.pipeline().run(url, title_hint=title_hint, text_hint=text)
        else:
            enrichment = VideoEnrichment(
                title=title_hint or _title(text, "video"),
                description=text,
                summary=text,
                status="local_file",
                metadata={"enrichment_status": "local_file", "file_size": file_size},
            )
        metadata = {
            "capture_id": capture.id,
            "source": "video",
            "file_size": file_size,
            **enrichment.metadata,
        }
        title = (enrichment.title or title_hint or _title(text, "video"))[:512]
        # Content is the clean transcript (plus slide texts); never seed it
        # with the bare link itself. A user note typed next to the link
        # survives with the URL removed. ``enrichment.metadata`` (including
        # its ``transcript`` key) is stored unchanged below.
        user_note = _strip_bare_url(text, url)
        content = _combine_text(
            user_note, enrichment.transcript, "\n".join(enrichment.slide_texts)
        )
        entry = await self._save_entry(
            capture,
            session,
            payload,
            {
                "title": title,
                "content": content,
                "summary": enrichment.summary,
                "url": url,
                "source": "video",
                "kind": "video",
                "metadata_json": metadata,
            },
        )
        if status is not None:
            status.set_result(kind="video", title=title)
        return {
            "kind": "video",
            "entry_id": entry.id,
            "source": "video",
            "file_size": file_size,
            "enrichment_status": enrichment.status,
            "comments_status": enrichment.comments_status,
            "errors": sorted(enrichment.errors),
        }


async def process_capture(
    capture: Capture, session: AsyncSession, router: AIRouter | None = None
) -> dict:
    return await CaptureProcessor(router).process(capture, session)


async def process_video_capture(
    capture: Capture, session: AsyncSession, router: AIRouter | None = None
) -> dict:
    return await VideoCaptureProcessor(router).process(capture, session)
