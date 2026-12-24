"""AI Provider abstraction with OpenAI-compatible implementation."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings

settings = get_settings()
from app.schemas.ai import AIProviderRequest, AIProviderResponse, ExtractedCard, IntentResult

logger = logging.getLogger(__name__)


def _parse_json_content(content: str | None) -> Any:
    """Parse JSON from model output, tolerating markdown code fences and prose around it."""
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```\s*$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start == -1:
            raise
        return json.JSONDecoder().raw_decode(text[start:])[0]


def _title_stems(title: str) -> set[str]:
    """Return coarse lowercase stems for duplicate task detection."""
    words = re.findall(r"[a-zа-яё0-9]+", (title or "").lower())
    return {w[:3] for w in words if w}


def _cards_from_payload(data: dict[str, Any]) -> list[ExtractedCard]:
    """Convert an extraction JSON payload ({cards, tasks}) into ExtractedCard objects."""
    cards: list[ExtractedCard] = []
    seen: set[tuple[bool, str]] = set()

    def _add(card: ExtractedCard) -> None:
        key = (card.is_task, card.title.strip().lower())
        if key in seen:
            return
        if card.is_task:
            # Drop near-duplicate tasks from one AI response, e.g.
            # "Мама" and "Позвонить маме" produced for one message.
            new_stems = _title_stems(card.title)
            if new_stems:
                for idx, existing in enumerate(cards):
                    if not existing.is_task:
                        continue
                    existing_stems = _title_stems(existing.title)
                    if existing_stems and (
                        new_stems <= existing_stems or existing_stems <= new_stems
                    ):
                        logger.info(
                            "Skipping duplicate task '%s' (similar to '%s')",
                            card.title,
                            existing.title,
                        )
                        # Keep the more descriptive title ("Позвонить маме" over "Мама").
                        if len(card.title.strip()) > len(existing.title.strip()):
                            cards[idx] = card
                        return
        seen.add(key)
        cards.append(card)

    for raw in data.get("cards", []) or []:
        try:
            _add(ExtractedCard(**{**raw, "type": raw.get("type") or "Note"}))
        except (ValueError, TypeError) as exc:
            logger.warning("Skipping invalid extracted card: %s", exc)
    for raw in data.get("tasks", []) or []:
        try:
            _add(ExtractedCard(**{**raw, "type": "Task", "is_task": True}))
        except (ValueError, TypeError) as exc:
            logger.warning("Skipping invalid extracted task: %s", exc)
    return cards


class AIProvider(ABC):
    """Abstract base class for AI providers."""

    @abstractmethod
    async def chat_completion(self, request: AIProviderRequest) -> AIProviderResponse:
        """Generate chat completion."""

    @abstractmethod
    async def classify_intent(self, text: str, context: dict[str, Any] | None = None) -> IntentResult:
        """Classify user intent and extract structured data."""

    @abstractmethod
    async def extract_from_text(self, text: str, context: dict[str, Any] | None = None) -> list[ExtractedCard]:
        """Extract structured cards from free text."""

    @abstractmethod
    async def extract_from_image(self, image_url: str, prompt: str | None = None) -> ExtractedCard | None:
        """Extract structured data from image (vision)."""

    @abstractmethod
    async def transcribe_audio(self, audio_path: str) -> str | None:
        """Transcribe audio file to text."""

    @abstractmethod
    async def is_available(self) -> bool:
        """Check if provider is available (has valid credentials, not rate-limited)."""


class OpenAICompatibleProvider(AIProvider):
    """OpenAI-compatible API provider (works with OpenAI, OmniRoute, local models)."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
    ):
        self.api_key = api_key or settings.ai_api_key
        self.base_url = (base_url or settings.ai_base_url).rstrip("/")
        self.model = model or settings.ai_model
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                timeout=self.timeout,
            )
        return self._client

    async def close(self) -> None:
        """Close HTTP client."""
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def chat_completion(self, request: AIProviderRequest) -> AIProviderResponse:
        """Call chat completions endpoint."""
        client = await self._get_client()

        payload = {
            "model": self.model,
            "messages": request.messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if request.response_format:
            payload["response_format"] = request.response_format

        try:
            resp = await client.post("/chat/completions", json=payload)
            resp.raise_for_status()
            data = resp.json()

            choice = data["choices"][0]
            content = choice["message"]["content"]

            usage = data.get("usage")
            return AIProviderResponse(
                content=content,
                usage=usage,
                model=data.get("model"),
            )
        except httpx.HTTPStatusError as e:
            logger.error("AI API error: %s - %s", e.response.status_code, e.response.text)
            raise
        except Exception as e:
            logger.error("AI request failed: %s", e)
            raise

    async def classify_intent(self, text: str, context: dict[str, Any] | None = None) -> IntentResult:
        """Classify intent using structured output."""
        from app.ai.prompts import INTENT_CLASSIFIER_PROMPT

        messages = [
            {"role": "system", "content": INTENT_CLASSIFIER_PROMPT},
            {"role": "user", "content": text},
        ]

        if context:
            context_str = json.dumps(context, ensure_ascii=False)
            messages.append({"role": "system", "content": f"Context: {context_str}"})

        request = AIProviderRequest(
            messages=messages,
            temperature=0.1,
            max_tokens=1500,
            response_format={"type": "json_object"},
        )

        try:
            response = await self.chat_completion(request)
            data = _parse_json_content(response.content)
            return IntentResult(**data)
        except (json.JSONDecodeError, ValueError, httpx.HTTPError) as e:
            logger.error("Intent classification failed: %s", e)
            # Return fallback
            return IntentResult(
                intent="unknown",
                confidence=0.0,
                raw_text=text,
                clarification_questions=["Не удалось понять запрос. Попробуйте переформулировать."],
            )

    async def extract_from_text(self, text: str, context: dict[str, Any] | None = None) -> list[ExtractedCard]:
        """Extract structured cards from text."""
        from app.ai.prompts import EXTRACTION_PROMPT

        messages = [
            {"role": "system", "content": EXTRACTION_PROMPT},
            {"role": "user", "content": text},
        ]

        if context:
            context_str = json.dumps(context, ensure_ascii=False)
            messages.append({"role": "system", "content": f"Context: {context_str}"})

        request = AIProviderRequest(
            messages=messages,
            temperature=0.1,
            max_tokens=2000,
            response_format={"type": "json_object"},
        )

        try:
            response = await self.chat_completion(request)
            data = _parse_json_content(response.content)
            return _cards_from_payload(data)
        except (json.JSONDecodeError, ValueError, httpx.HTTPError) as e:
            logger.error("Text extraction failed: %s", e)
            return []

    async def extract_from_image(self, image_url: str, prompt: str | None = None) -> ExtractedCard | None:
        """Extract data from image using vision model."""
        from app.ai.prompts import VISION_EXTRACTION_PROMPT

        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt or VISION_EXTRACTION_PROMPT},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            }
        ]

        request = AIProviderRequest(
            messages=messages,
            temperature=0.1,
            max_tokens=1500,
            response_format={"type": "json_object"},
        )

        try:
            response = await self.chat_completion(request)
            data = json.loads(response.content)
            return ExtractedCard(**data)
        except (json.JSONDecodeError, ValueError, httpx.HTTPError) as e:
            logger.error("Image extraction failed: %s", e)
            return None

    @staticmethod
    def _guess_audio_mime(path: str) -> str:
        """Guess MIME type from file extension."""
        ext = Path(path).suffix.lower()
        return {
            ".m4a": "audio/mp4",
            ".mp4": "audio/mp4",
            ".aac": "audio/aac",
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".ogg": "audio/ogg",
            ".webm": "audio/webm",
            ".flac": "audio/flac",
        }.get(ext, "audio/mp4")

    async def transcribe_audio(self, audio_path: str) -> str | None:
        """Transcribe audio using Whisper-compatible endpoint."""
        from pathlib import Path
        client = await self._get_client()

        def _read_audio_file(path: str) -> bytes:
            with open(path, "rb") as f:
                return f.read()

        try:
            audio_bytes = await asyncio.to_thread(_read_audio_file, audio_path)
            mime = self._guess_audio_mime(audio_path)
            files = {"file": (Path(audio_path).name, audio_bytes, mime)}
            data = {"model": settings.AI_AUDIO_MODEL}
            resp = await client.post("/audio/transcriptions", files=files, data=data)
            resp.raise_for_status()
            return resp.json().get("text")
        except (httpx.HTTPError, json.JSONDecodeError, OSError) as e:
            logger.error("Audio transcription failed: %s", e)
            return None

    async def is_available(self) -> bool:
        """Check if provider is available."""
        if not self.api_key:
            return False
        try:
            client = await self._get_client()
            resp = await client.get("/models", timeout=5.0)
            return resp.status_code == 200
        except httpx.HTTPError:
            return False


class GeminiInteractionsProvider(AIProvider):
    """Google Gemini Interactions API provider (/v1beta/interactions)."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | None = None,
    ):
        self.api_key = api_key or settings.ai_api_key
        self.base_url = (base_url or settings.ai_base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self.model = model or settings.ai_model
        self.timeout = timeout or settings.AI_TIMEOUT_SECONDS
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={
                    "x-goog-api-key": self.api_key or "",
                    "Content-Type": "application/json",
                },
                timeout=self.timeout,
            )
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    @staticmethod
    def _extract_text(data: dict[str, Any]) -> str:
        parts: list[str] = []
        for step in data.get("steps", []) or []:
            if step.get("type") != "model_output":
                continue
            for item in step.get("content", []) or []:
                if item.get("type") == "text" and item.get("text"):
                    parts.append(item["text"])
        if not parts:
            # Fallback for a simple `output_text` style response
            if isinstance(data.get("output_text"), str):
                return data["output_text"]
        return "".join(parts)

    async def chat_completion(self, request: AIProviderRequest) -> AIProviderResponse:
        system_parts: list[str] = []
        input_parts: list[str] = []
        for msg in request.messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if isinstance(content, list):
                content = " ".join(
                    str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"
                )
            if role == "system":
                system_parts.append(str(content))
            else:
                input_parts.append(str(content))

        payload: dict[str, Any] = {
            "model": request.model or self.model,
            "input": "\n\n".join(input_parts),
            "generation_config": {
                "temperature": request.temperature,
                "max_output_tokens": request.max_tokens,
            },
        }
        if system_parts:
            payload["system_instruction"] = "\n\n".join(system_parts)

        client = await self._get_client()
        try:
            resp = await client.post("/interactions", json=payload)
            resp.raise_for_status()
            data = resp.json()
            raw_usage = data.get("usage") or {}
            usage = {
                key: int(raw_usage[src])
                for key, src in (
                    ("prompt_tokens", "total_input_tokens"),
                    ("completion_tokens", "total_output_tokens"),
                    ("total_tokens", "total_tokens"),
                )
                if isinstance(raw_usage.get(src), int)
            }
            return AIProviderResponse(
                content=self._extract_text(data),
                usage=usage or None,
                model=data.get("model"),
            )
        except httpx.HTTPStatusError as e:
            logger.error("Gemini API error: %s - %s", e.response.status_code, e.response.text[:500])
            raise
        except Exception as e:
            logger.error("Gemini request failed: %s", e)
            raise

    async def classify_intent(self, text: str, context: dict[str, Any] | None = None) -> IntentResult:
        from app.ai.prompts import INTENT_CLASSIFIER_PROMPT

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": INTENT_CLASSIFIER_PROMPT},
            {"role": "user", "content": text},
        ]
        if context:
            messages.append({"role": "system", "content": f"Context: {json.dumps(context, ensure_ascii=False)}"})

        try:
            response = await self.chat_completion(
                AIProviderRequest(messages=messages, temperature=0.1, max_tokens=2500)
            )
            return IntentResult(**_parse_json_content(response.content))
        except (json.JSONDecodeError, ValueError, TypeError, httpx.HTTPError) as e:
            logger.error("Gemini intent classification failed: %s", e)
            return IntentResult(
                intent="unknown",
                confidence=0.0,
                raw_text=text,
                clarification_questions=["Не удалось понять запрос. Попробуйте переформулировать."],
            )

    async def extract_from_text(self, text: str, context: dict[str, Any] | None = None) -> list[ExtractedCard]:
        from app.ai.prompts import EXTRACTION_PROMPT

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": EXTRACTION_PROMPT},
            {"role": "user", "content": text},
        ]
        if context:
            messages.append({"role": "system", "content": f"Context: {json.dumps(context, ensure_ascii=False)}"})

        try:
            response = await self.chat_completion(
                AIProviderRequest(messages=messages, temperature=0.1, max_tokens=3000)
            )
            data = _parse_json_content(response.content)
            return _cards_from_payload(data)
        except (json.JSONDecodeError, ValueError, TypeError, httpx.HTTPError) as e:
            logger.error("Gemini text extraction failed: %s", e)
            return []

    async def extract_from_image(self, image_url: str, prompt: str | None = None) -> ExtractedCard | None:
        # Vision via Interactions API is not implemented yet
        return None

    async def transcribe_audio(self, audio_path: str) -> str | None:
        """Transcribe audio using Gemini generateContent with inline audio data."""
        import base64 as _b64

        path = Path(audio_path)
        if not path.exists():
            logger.error("Audio file not found: %s", audio_path)
            return None
        try:
            audio_bytes = await asyncio.to_thread(path.read_bytes)
        except OSError as e:
            logger.error("Failed to read audio %s: %s", audio_path, e)
            return None
        if not audio_bytes:
            logger.error("Audio file is empty: %s", audio_path)
            return None

        mime = OpenAICompatibleProvider._guess_audio_mime(audio_path)
        model = (settings.ai_model or "gemini-2.5-flash").strip().replace("models/", "")
        payload = {
            "contents": [
                {
                    "parts": [
                        {
                            "text": (
                                "Transcribe this audio verbatim in its original language. "
                                "Return ONLY the transcription text, without commentary."
                            )
                        },
                        {
                            "inline_data": {
                                "mime_type": mime,
                                "data": _b64.b64encode(audio_bytes).decode("ascii"),
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {"temperature": 0.0},
        }

        client = await self._get_client()
        try:
            resp = await client.post(f"/models/{model}:generateContent", json=payload)
            resp.raise_for_status()
            data = resp.json()
            parts: list[str] = []
            for cand in data.get("candidates", []) or []:
                content = cand.get("content") or {}
                for part in content.get("parts", []) or []:
                    if part.get("text"):
                        parts.append(part["text"])
            text = "".join(parts).strip()
            return text or None
        except httpx.HTTPStatusError as e:
            logger.error(
                "Gemini transcription API error: %s - %s",
                e.response.status_code,
                e.response.text[:500],
            )
            return None
        except Exception as e:  # noqa: BLE001
            logger.error("Gemini transcription failed: %s", e)
            return None

    async def is_available(self) -> bool:
        return bool(self.api_key)


class MockAIProvider(AIProvider):
    """Mock provider for testing and when AI is disabled."""

    async def chat_completion(self, request: AIProviderRequest) -> AIProviderResponse:
        return AIProviderResponse(content='{"intent": "unknown", "confidence": 0.0, "raw_text": "mock"}')

    async def classify_intent(self, text: str, context: dict[str, Any] | None = None) -> IntentResult:
        return IntentResult(
            intent="unknown",
            confidence=0.0,
            raw_text=text,
            clarification_questions=["AI отключен. Добавьте AI_API_KEY для включения."],
        )

    async def extract_from_text(self, text: str, context: dict[str, Any] | None = None) -> list[ExtractedCard]:
        return []

    async def extract_from_image(self, image_url: str, prompt: str | None = None) -> ExtractedCard | None:
        return None

    async def transcribe_audio(self, audio_path: str) -> str | None:
        return None

    async def is_available(self) -> bool:
        return False


def create_ai_provider() -> AIProvider:
    """Factory function to create AI provider based on settings."""
    if not settings.ai_configured or not settings.ai_api_key:
        logger.warning("AI disabled or no API key - using mock provider")
        return MockAIProvider()

    if settings.AI_PROVIDER.strip().lower() in ("gemini", "google"):
        return GeminiInteractionsProvider()

    return OpenAICompatibleProvider()