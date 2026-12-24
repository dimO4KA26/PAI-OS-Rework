"""Capture processing shared by the atomic workers."""

import asyncio
import base64
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import AIConfigurationError, AIResponse, AIRouter, ImageInput
from app.core.net import async_validate_external_url
from app.core.time import to_utc
from app.db.models import Capture
from app.db.repositories import EntryRepository, HabitRepository, TaskRepository

CLASSIFICATION_PROMPT = (
    "Классифицируй ввод пользователя. Верни только JSON с полями kind, title, summary, due_at. "
    "kind: entry, task, habit, movie или product. "
    "Если срок не назван явно, due_at должен быть null. "
    "Не выдумывай факты; используй только ввод пользователя."
)


def _payload_text(payload: dict) -> str:
    for key in ("text", "content", "transcript", "description", "summary"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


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


async def _read_file(path: str) -> bytes:
    return await asyncio.to_thread(Path(path).read_bytes)


async def _audio_bytes(payload: dict) -> tuple[bytes | None, str, str]:
    audio = payload.get("audio")
    if isinstance(audio, dict):
        filename = audio.get("filename") or "audio.ogg"
        mime_type = audio.get("mime_type") or "audio/ogg"
        if audio.get("path"):
            return await _read_file(str(audio["path"])), str(filename), str(mime_type)
        return _decode_bytes(audio), str(filename), str(mime_type)
    return _decode_bytes(audio), "audio.ogg", "audio/ogg"


async def _images(payload: dict) -> list[ImageInput]:
    values = payload.get("images") or payload.get("image") or []
    if not isinstance(values, list):
        values = [values]
    result: list[ImageInput] = []
    for value in values:
        if isinstance(value, ImageInput):
            result.append(value)
        elif isinstance(value, dict):
            if value.get("path"):
                data = await _read_file(str(value["path"]))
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


class CaptureProcessor:
    def __init__(self, router: AIRouter | None = None) -> None:
        self.router = router

    async def process(self, capture: Capture, session: AsyncSession) -> dict:
        if capture.source == "video":
            raise ValueError("Video captures must use the video worker")
        payload = capture.payload or {}
        text = _payload_text(payload)
        url = payload.get("url") if isinstance(payload.get("url"), str) else None
        if capture.source == "link" or url:
            await async_validate_external_url(url)
        ai_response: AIResponse | None = None
        if self.router and capture.source == "voice" and not text:
            audio, filename, mime_type = await _audio_bytes(payload)
            if audio:
                ai_response = await self.router.audio(
                    audio, audio_filename=filename, audio_mime_type=mime_type
                )
                text = ai_response.text
        if capture.source == "photo":
            images = await _images(payload)
            if self.router and images:
                ai_response = await self.router.vision(
                    "Опиши фото по фактам, без выдуманных деталей.", images
                )
                text = ai_response.text
        classification: dict = {}
        if self.router and text:
            try:
                classification_response = await self.router.text(
                    f"{CLASSIFICATION_PROMPT}\n\nВвод: {text}"
                )
                classification = _classification(classification_response.text)
                ai_response = ai_response or classification_response
            except AIConfigurationError:
                classification = {}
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
            "ai_provider": ai_response.provider if ai_response else None,
            "ai_model": ai_response.model if ai_response else None,
        }
        if kind == "task":
            due_at = _due_at(classification.get("due_at")) or _due_at(payload.get("due_at"))
            task = await TaskRepository(session).create(
                capture.user_id,
                title,
                description=text or summary,
                due_at=due_at,
                due_source="ai"
                if due_at and classification.get("due_at")
                else "explicit"
                if due_at
                else "manual",
            )
            return {"kind": kind, "task_id": task.id, **metadata}
        if kind == "habit":
            habit = await HabitRepository(session).create(capture.user_id, title, summary or None)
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
        return {"kind": kind, "entry_id": entry.id, **metadata}


class VideoCaptureProcessor:
    def __init__(self, router: AIRouter | None = None) -> None:
        self.router = router

    async def process(self, capture: Capture, session: AsyncSession) -> dict:
        if capture.source != "video":
            raise ValueError("Non-video capture passed to the video worker")
        payload = capture.payload or {}
        url = payload.get("url") if isinstance(payload.get("url"), str) else None
        file_path = payload.get("file_path") if isinstance(payload.get("file_path"), str) else None
        file_size: int | None = None
        if url:
            await async_validate_external_url(url)
        elif file_path:
            stat = await asyncio.to_thread(Path(file_path).stat)
            file_size = stat.st_size
            if not file_size:
                raise ValueError("Video file is empty")
        else:
            await async_validate_external_url(None)
        text = _payload_text(payload)
        title = (
            payload.get("title")
            if isinstance(payload.get("title"), str)
            else _title(text, "video", url)
        )
        summary = payload.get("summary") if isinstance(payload.get("summary"), str) else ""
        ai_response: AIResponse | None = None
        if self.router and text and not summary:
            try:
                ai_response = await self.router.text(
                    f"Кратко опиши видео по этому вводу без выдуманных фактов: {text}"
                )
                summary = ai_response.text
            except AIConfigurationError:
                pass
        metadata = {
            "capture_id": capture.id,
            "source": "video",
            "file_size": file_size,
            "ai_provider": ai_response.provider if ai_response else None,
            "ai_model": ai_response.model if ai_response else None,
        }
        entry = await EntryRepository(session).create(
            capture.user_id,
            title=title,
            content=text,
            summary=summary,
            source="video",
            kind="video",
            url=url,
            capture_id=capture.id,
            metadata_json=metadata,
        )
        return {"kind": "video", "entry_id": entry.id, **metadata}


async def process_capture(
    capture: Capture, session: AsyncSession, router: AIRouter | None = None
) -> dict:
    return await CaptureProcessor(router).process(capture, session)


async def process_video_capture(
    capture: Capture, session: AsyncSession, router: AIRouter | None = None
) -> dict:
    return await VideoCaptureProcessor(router).process(capture, session)
