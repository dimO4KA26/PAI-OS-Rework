"""Intent Router - Classifies user input and routes to appropriate handlers."""
from __future__ import annotations

import logging
from typing import Any

from app.ai.provider import AIProvider, create_ai_provider
from app.schemas.ai import ExtractedCard, IntentResult

logger = logging.getLogger(__name__)


class IntentRouter:
    """Routes user messages to appropriate intent handlers with AI fallback."""

    def __init__(self, ai_provider: AIProvider | None = None):
        self.ai = ai_provider or create_ai_provider()

    async def classify(self, text: str, context: dict[str, Any] | None = None) -> IntentResult:
        """
        Classify user intent with AI.
        Falls back to keyword-based classification if AI unavailable.
        """
        if await self.ai.is_available():
            try:
                return await self.ai.classify_intent(text, context or {})
            except (RuntimeError, ValueError) as e:
                logger.warning("AI classification failed, using fallback: %s", e)

        # Fallback: keyword-based classification
        return self._fallback_classify(text)

    async def extract(self, text: str, context: dict[str, Any] | None = None) -> list[ExtractedCard]:
        """
        Extract structured cards from text using AI.
        Returns empty list if AI unavailable.
        """
        if await self.ai.is_available():
            try:
                return await self.ai.extract_from_text(text, context or {})
            except (RuntimeError, ValueError) as e:
                logger.warning("AI extraction failed: %s", e)
        return []

    async def extract_from_image(self, image_url: str, prompt: str | None = None) -> ExtractedCard | None:
        """Extract data from image using AI vision."""
        if await self.ai.is_available():
            try:
                return await self.ai.extract_from_image(image_url, prompt)
            except (RuntimeError, ValueError) as e:
                logger.warning("AI image extraction failed: %s", e)
        return None

    async def chat(self, text: str) -> str | None:
        """Free-form chat reply via the configured AI provider."""
        if not await self.ai.is_available():
            return None
        try:
            from app.ai.prompts import SYSTEM_PROMPT
            from app.schemas.ai import AIProviderRequest

            response = await self.ai.chat_completion(
                AIProviderRequest(
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": text},
                    ],
                    temperature=0.4,
                    max_tokens=1000,
                )
            )
            return response.content
        except Exception as exc:  # noqa: BLE001
            logger.warning("AI chat failed: %s", exc)
            return None

    async def extract_from_url(self, url: str) -> ExtractedCard | None:
        """Build a card from URL metadata (no AI required), enriching with AI if available."""
        from app.ai.extractors import classify_url_type, fetch_url_metadata

        metadata = await fetch_url_metadata(url)
        if metadata.get("error"):
            return None

        page_type = classify_url_type(metadata)
        title = (metadata.get("title") or metadata.get("domain") or url).strip()[:512]
        image = metadata.get("image")
        if not (isinstance(image, str) and image.startswith(("http://", "https://"))):
            image = None
        details = {
            k: v
            for k, v in metadata.items()
            if k not in ("title", "description", "image", "url", "json_ld", "error")
            and v not in (None, "", [], {})
        }
        try:
            return ExtractedCard(
                type=page_type,
                title=title,
                description=metadata.get("description"),
                source="web",
                source_url=url,
                image_url=image,
                tags=[str(t) for t in (metadata.get("tags") or [])][:20],
                details=details,
                raw_input=url,
            )
        except ValueError as exc:
            logger.warning("Could not build card from URL %s: %s", url, exc)
            return None

    async def transcribe_audio(self, audio_path: str) -> str | None:
        """Transcribe audio using AI."""
        if await self.ai.is_available():
            try:
                return await self.ai.transcribe_audio(audio_path)
            except (RuntimeError, ValueError) as e:
                logger.warning("AI audio transcription failed: %s", e)
        return None

    def _fallback_classify(self, text: str) -> IntentResult:
        """Simple keyword-based intent classification (no AI needed)."""
        text_lower = text.lower().strip()

        # Undo
        if any(kw in text_lower for kw in ["отмени", "undo", "верни назад", "отмена"]):
            return IntentResult(
                intent="undo",
                confidence=0.9,
                raw_text=text,
            )

        # Today
        if any(kw in text_lower for kw in ["сегодня", "план на сегодня", "что на сегодня", "today"]):
            return IntentResult(
                intent="today",
                confidence=0.8,
                raw_text=text,
            )

        # Inbox
        if any(kw in text_lower for kw in ["входящие", "inbox", "необработанн"]):
            return IntentResult(
                intent="inbox",
                confidence=0.8,
                raw_text=text,
            )

        # List tasks
        if any(kw in text_lower for kw in ["задачи", "список задач", "покажи задачи", "мои задачи"]):
            return IntentResult(
                intent="list_tasks",
                confidence=0.7,
                raw_text=text,
            )

        # List entries
        if any(kw in text_lower for kw in ["записи", "карточки", "список запис", "покажи запис"]):
            return IntentResult(
                intent="list_entries",
                confidence=0.7,
                raw_text=text,
            )

        # Search
        if any(kw in text_lower for kw in ["найди", "поиск", "search", "где ", "что про "]):
            return IntentResult(
                intent="search",
                confidence=0.7,
                entities={"query": text},
                raw_text=text,
            )

        # Backup
        if any(kw in text_lower for kw in ["бэкап", "backup", "сохрани базу", "экспорт"]):
            return IntentResult(
                intent="backup",
                confidence=0.8,
                raw_text=text,
            )

        # Help
        if any(kw in text_lower for kw in ["помощь", "help", "как пользоваться", "команды"]):
            return IntentResult(
                intent="help",
                confidence=0.9,
                raw_text=text,
            )

        # Create task (has time indicators)
        time_keywords = ["завтра", "через", "к ", "в ", ":", "утром", "вечером", "днем", "послезавтра"]
        if any(kw in text_lower for kw in time_keywords) or any(
            c.isdigit() for c in text if ":" in text
        ):
            return IntentResult(
                intent="create_task",
                confidence=0.6,
                entities={"title": text},
                raw_text=text,
                needs_clarification=True,
                clarification_questions=["Уточните дедлайн и приоритет задачи?"],
            )

        # Default: create entry or chat
        return IntentResult(
            intent="create_entry",
            confidence=0.5,
            entities={"title": text[:100]},
            raw_text=text,
            needs_clarification=True,
            clarification_questions=["Что именно сохранить? Укажите тип: идея, заметка, фильм, товар, место, рецепт, цель..."],
        )


class ClarificationManager:
    """Manages multi-turn clarification dialogs."""

    def __init__(self):
        self._pending: dict[int, dict[str, Any]] = {}  # user_id -> pending clarification

    def set_pending(self, user_id: int, data: dict[str, Any]) -> None:
        """Store pending clarification for user."""
        self._pending[user_id] = data

    def get_pending(self, user_id: int) -> dict[str, Any] | None:
        """Get and clear pending clarification."""
        return self._pending.pop(user_id, None)

    def has_pending(self, user_id: int) -> bool:
        """Check if user has pending clarification."""
        return user_id in self._pending


# Global clarification manager
clarification_manager = ClarificationManager()