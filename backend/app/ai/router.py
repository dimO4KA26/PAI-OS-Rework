"""Role-based routing, retries and free-tier fallback."""

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin, urlsplit

import httpx

from app.ai.providers import GeminiProvider, GroqProvider, OpenAICompatibleProvider
from app.ai.types import (
    AIConfigurationError,
    AIProvider,
    AIProviderError,
    AIRequest,
    AIResponse,
    AIRole,
    ImageInput,
)
from app.core.config import Settings
from app.core.net import async_validate_external_url

logger = logging.getLogger(__name__)


def _hostname(url: str | None) -> str | None:
    if not url:
        return None
    try:
        return urlsplit(url).hostname
    except ValueError:
        return None


class AIRouter:
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None] | None] | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.client = client or httpx.AsyncClient(
            timeout=settings.ai_request_timeout_seconds, transport=transport
        )
        self._owns_client = client is None
        self.sleep = sleep or asyncio.sleep

    def _primary(self, role: AIRole) -> tuple[AIProvider, str] | None:
        name = getattr(self.settings, f"ai_{role.value}_provider", "").lower()
        model = getattr(self.settings, f"ai_{role.value}_model", "")
        if not name or name == "none":
            return None
        if not model:
            raise AIConfigurationError(f"No model configured for AI role {role.value}")
        if name == "gemini":
            if not self.settings.gemini_api_key:
                raise AIConfigurationError("Gemini API key is not configured")
            return GeminiProvider(
                self.client, self.settings.gemini_api_key, self.settings.gemini_base_url
            ), model
        if name == "groq":
            if not self.settings.groq_api_key:
                raise AIConfigurationError("Groq API key is not configured")
            return GroqProvider(
                self.client, self.settings.groq_api_key, self.settings.groq_base_url
            ), model
        if name in {"openrouter", "omniroute", "openai-compatible"}:
            return self._compatible(name, model), model
        raise AIConfigurationError(f"Unsupported AI provider: {name}")

    def _compatible(self, name: str, model: str) -> OpenAICompatibleProvider:
        if name == "openrouter":
            base = self.settings.ai_fallback_base_url or self.settings.openrouter_base_url
            key = self.settings.ai_fallback_api_key or self.settings.openrouter_api_key
            if (
                not self.settings.ai_fallback_base_url
                and not key
                and self.settings.omniroute_base_url
            ):
                name = "omniroute"
                base = self.settings.omniroute_base_url
                key = self.settings.omniroute_api_key
            elif self.settings.ai_fallback_base_url and _hostname(base) not in {
                "openrouter.ai",
                "www.openrouter.ai",
            }:
                name = "openai-compatible"
            elif not key:
                raise AIConfigurationError("OpenRouter API key is not configured")
        elif name == "omniroute":
            base = self.settings.ai_fallback_base_url or self.settings.omniroute_base_url
            key = self.settings.ai_fallback_api_key or self.settings.omniroute_api_key
            if not base:
                raise AIConfigurationError("OmniRoute URL is not configured")
        else:
            base = self.settings.ai_fallback_base_url
            key = self.settings.ai_fallback_api_key
            if not base:
                raise AIConfigurationError("OpenAI-compatible fallback URL is not configured")
        try:
            parsed = urlsplit(base)
        except ValueError as exc:
            raise AIConfigurationError("OpenAI-compatible fallback URL is invalid") from exc
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise AIConfigurationError("OpenAI-compatible fallback URL is invalid")
        return OpenAICompatibleProvider(
            self.client, name, base, key, referer=self.settings.public_base_url
        )

    def _fallback(self, role: AIRole) -> tuple[AIProvider, str] | None:
        name = self.settings.ai_fallback_provider.lower()
        if not name or name == "none":
            return None
        if name == "openrouter":
            override_host = _hostname(self.settings.ai_fallback_base_url)
            if self.settings.ai_fallback_base_url and override_host not in {
                "openrouter.ai",
                "www.openrouter.ai",
            }:
                name = "openai-compatible"
            elif (
                not self.settings.ai_fallback_base_url
                and not self.settings.ai_fallback_api_key
                and not self.settings.openrouter_api_key
                and self.settings.omniroute_base_url
            ):
                name = "omniroute"
        model = (
            getattr(self.settings, f"ai_{role.value}_fallback_model", None)
            or self.settings.ai_fallback_model
        )
        if not model and name == "openrouter" and role != AIRole.audio:
            model = "openrouter/free"
        if not model and name in {"omniroute", "openai-compatible"}:
            model = getattr(self.settings, f"ai_{role.value}_model", None)
        if not model:
            return None
        try:
            return self._compatible(name, model), model
        except AIConfigurationError:
            return None

    async def _sleep(self, delay: float) -> None:
        result = self.sleep(delay)
        if inspect.isawaitable(result):
            await result

    async def _call(
        self,
        provider: AIProvider,
        model: str,
        request: AIRequest,
        *,
        fallback_available: bool,
    ) -> AIResponse:
        for attempt in range(1, self.settings.ai_retry_max_attempts + 1):
            try:
                response = await provider.generate(request, model)
            except httpx.TransportError as exc:
                error = AIProviderError(
                    provider.name, f"{provider.name} transport failed", retryable=True
                )
                if attempt >= self.settings.ai_retry_max_attempts:
                    raise error from exc
                await self._sleep(self.settings.ai_retry_backoff_seconds * (2 ** (attempt - 1)))
                continue
            except AIProviderError as exc:
                if exc.status_code == 429 and fallback_available:
                    raise
                if not exc.retryable or attempt >= self.settings.ai_retry_max_attempts:
                    raise
                delay = exc.retry_after
                if delay is None:
                    delay = self.settings.ai_retry_backoff_seconds * (2 ** (attempt - 1))
                await self._sleep(delay)
                continue
            logger.info(
                "AI provider succeeded: %s (role=%s, model=%s)",
                response.provider,
                request.role.value,
                response.model,
            )
            return response
        raise AIProviderError(provider.name, f"{provider.name} retries exhausted", retryable=True)

    async def _image(self, image: ImageInput) -> ImageInput:
        if image.url is not None:
            await async_validate_external_url(image.url)
        if image.data:
            return image
        if image.url is None:
            await async_validate_external_url(None)
        url = image.url
        for _ in range(6):
            url = await async_validate_external_url(url)
            async with self.client.stream(
                "GET", url, headers={"Accept": "image/*"}, follow_redirects=False
            ) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise AIConfigurationError("Image redirect has no location")
                    url = urljoin(url, location)
                    continue
                if response.status_code != 200:
                    raise AIProviderError("image", f"Image returned HTTP {response.status_code}")
                mime_type = (
                    response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                )
                if not mime_type.startswith("image/"):
                    mime_type = image.mime_type
                content_length = response.headers.get("content-length", "")
                if content_length.isdigit() and int(content_length) > 8 * 1024 * 1024:
                    raise AIConfigurationError("Image exceeds 8 MiB")
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > 8 * 1024 * 1024:
                        raise AIConfigurationError("Image exceeds 8 MiB")
                if not data:
                    raise AIConfigurationError("Image is empty")
                return ImageInput(data=bytes(data), mime_type=mime_type, url=image.url)
        raise AIConfigurationError("Too many image redirects")

    async def route(
        self,
        role: AIRole | str | AIRequest | None = None,
        prompt: str = "",
        *,
        request: AIRequest | None = None,
        model: str | None = None,
        system_prompt: str | None = None,
        audio: bytes | None = None,
        audio_filename: str = "audio.ogg",
        audio_mime_type: str = "audio/ogg",
        images: list[ImageInput] | tuple[ImageInput, ...] | None = None,
    ) -> AIResponse:
        if isinstance(role, AIRequest):
            request = role
        if request is None:
            if role is None:
                raise AIConfigurationError("AI role is required")
            request = AIRequest(
                role=AIRole(role),
                prompt=prompt,
                system_prompt=system_prompt,
                audio=audio,
                audio_filename=audio_filename,
                audio_mime_type=audio_mime_type,
                images=tuple(images or ()),
            )
        normalized_images: list[ImageInput] = []
        for image in request.images:
            if isinstance(image, ImageInput):
                item = image
            elif isinstance(image, dict):
                item = ImageInput(**image)
            else:
                raise AIConfigurationError("Vision images must be ImageInput objects")
            normalized_images.append(await self._image(item))
        request = AIRequest(
            role=request.role,
            prompt=request.prompt,
            system_prompt=request.system_prompt,
            audio=request.audio,
            audio_filename=request.audio_filename,
            audio_mime_type=request.audio_mime_type,
            images=tuple(normalized_images),
        )
        role = request.role
        fallback = self._fallback(role)
        try:
            primary = self._primary(role)
            if primary is None:
                raise AIConfigurationError(f"No primary AI provider for {role.value}")
            provider, primary_model = primary
            return await self._call(
                provider, model or primary_model, request, fallback_available=fallback is not None
            )
        except (AIConfigurationError, AIProviderError) as primary_error:
            if fallback is None:
                raise
            fallback_provider, fallback_model = fallback
            logger.warning(
                "AI fallback activated: %s (role=%s, primary_error=%s)",
                fallback_provider.name,
                role.value,
                type(primary_error).__name__,
            )
            return await self._call(
                fallback_provider, fallback_model, request, fallback_available=False
            )

    async def generate(
        self, role: AIRole | str | AIRequest | None = None, prompt: str = "", **kwargs: object
    ) -> AIResponse:
        return await self.route(role, prompt, **kwargs)

    async def text(self, prompt: str, **kwargs: object) -> AIResponse:
        return await self.route(AIRole.text, prompt, **kwargs)

    async def audio(self, audio: bytes, **kwargs: object) -> AIResponse:
        return await self.route(AIRole.audio, audio=audio, **kwargs)

    async def vision(self, prompt: str, images: list[ImageInput], **kwargs: object) -> AIResponse:
        return await self.route(AIRole.vision, prompt, images=images, **kwargs)

    async def search(self, prompt: str, **kwargs: object) -> AIResponse:
        return await self.route(AIRole.search, prompt, **kwargs)

    async def aclose(self) -> None:
        if self._owns_client:
            await self.client.aclose()

    async def __aenter__(self) -> "AIRouter":
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await self.aclose()
