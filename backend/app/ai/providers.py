"""Gemini, Groq and OpenAI-compatible provider adapters."""

import base64
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit

import httpx

from app.ai.types import AIConfigurationError, AIProviderError, AIRequest, AIResponse, AIRole
from app.core.time import utc_now


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if parsed.tzinfo is None:
            return None
        return max(0.0, (parsed - utc_now()).total_seconds())


def _json(response: httpx.Response, provider: str) -> dict:
    if response.status_code >= 400:
        status = response.status_code
        raise AIProviderError(
            provider,
            f"{provider} returned HTTP {status}",
            status_code=status,
            retry_after=_retry_after(response.headers.get("retry-after")),
            retryable=status in {408, 429} or status >= 500,
        )
    try:
        data = response.json()
    except ValueError as exc:
        raise AIProviderError(provider, f"{provider} returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise AIProviderError(provider, f"{provider} returned an invalid response")
    return data


class GeminiProvider:
    name = "gemini"

    def __init__(self, client: httpx.AsyncClient, api_key: str, base_url: str) -> None:
        self.client = client
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def generate(self, request: AIRequest, model: str) -> AIResponse:
        if request.role == AIRole.audio:
            raise AIConfigurationError("Gemini is not configured for audio transcription")
        parts: list[dict] = []
        if request.prompt:
            parts.append({"text": request.prompt})
        for image in request.images:
            if image.data is None:
                raise AIConfigurationError("Gemini vision requires image bytes")
            parts.append(
                {
                    "inline_data": {
                        "mime_type": image.mime_type,
                        "data": base64.b64encode(image.data).decode("ascii"),
                    }
                }
            )
        if not parts:
            raise AIConfigurationError("Gemini request is empty")
        body: dict = {"contents": [{"role": "user", "parts": parts}]}
        if request.system_prompt:
            body["system_instruction"] = {"parts": [{"text": request.system_prompt}]}
        if request.role == AIRole.search:
            body["tools"] = [{"google_search": {}}]
        model_name = quote(model.removeprefix("models/"), safe="-._")
        response = await self.client.post(
            f"{self.base_url}/models/{model_name}:generateContent",
            headers={"x-goog-api-key": self.api_key},
            json=body,
        )
        data = _json(response, self.name)
        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates[0], dict):
            raise AIProviderError(self.name, "Gemini returned no candidates")
        content = candidates[0].get("content") or {}
        text = "".join(
            part.get("text", "")
            for part in content.get("parts", [])
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ).strip()
        if not text:
            raise AIProviderError(self.name, "Gemini returned no text")
        return AIResponse(text=text, provider=self.name, model=model, role=request.role, raw=data)


class GroqProvider:
    name = "groq"

    def __init__(self, client: httpx.AsyncClient, api_key: str, base_url: str) -> None:
        self.client = client
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def generate(self, request: AIRequest, model: str) -> AIResponse:
        if request.role != AIRole.audio or not request.audio:
            raise AIConfigurationError("Groq Whisper requires audio bytes")
        # temperature=0 removes sampling noise (a source of looping output) and
        # verbose_json reports language/duration for diagnostics. Both fields
        # are optional for the API, and plain {"text": ...} responses stay
        # supported (see below).
        form: dict[str, str] = {
            "model": model,
            "temperature": "0",
            "response_format": "verbose_json",
        }
        if request.audio_language:
            form["language"] = request.audio_language
        response = await self.client.post(
            f"{self.base_url}/audio/transcriptions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            data=form,
            files={"file": (request.audio_filename, request.audio, request.audio_mime_type)},
        )
        data = _json(response, self.name)
        text = data.get("text")
        if not isinstance(text, str) or not text.strip():
            raise AIProviderError(self.name, "Groq returned no transcription")
        language = data.get("language")
        duration = data.get("duration")
        return AIResponse(
            text=text.strip(),
            provider=self.name,
            model=model,
            role=request.role,
            raw=data,
            language=language if isinstance(language, str) and language else None,
            duration=float(duration) if isinstance(duration, int | float) else None,
        )


class OpenAICompatibleProvider:
    def __init__(
        self,
        client: httpx.AsyncClient,
        name: str,
        base_url: str,
        api_key: str | None = None,
        referer: str | None = None,
    ) -> None:
        self.client = client
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.referer = referer

    def _endpoint(self, path: str) -> str:
        base = self.base_url
        if urlsplit(base).path in {"", "/"}:
            base += "/v1"
        return f"{base}/{path.lstrip('/')}"

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self.name == "openrouter":
            headers["X-Title"] = "Personal AI OS"
            if self.referer:
                headers["HTTP-Referer"] = self.referer
        return headers

    async def generate(self, request: AIRequest, model: str) -> AIResponse:
        if request.role == AIRole.audio:
            if not request.audio:
                raise AIConfigurationError("Audio fallback requires audio bytes")
            # Fallback gateways are not guaranteed to understand verbose_json,
            # so only the optional language hint is forwarded here.
            form: dict[str, str] = {"model": model}
            if request.audio_language:
                form["language"] = request.audio_language
            response = await self.client.post(
                self._endpoint("audio/transcriptions"),
                headers=self._headers(),
                data=form,
                files={"file": (request.audio_filename, request.audio, request.audio_mime_type)},
            )
            data = _json(response, self.name)
            text = data.get("text")
        else:
            messages: list[dict] = []
            system_prompt = request.system_prompt
            if request.role == AIRole.search:
                honesty = (
                    "Если у тебя нет доступа к актуальному веб-поиску, не выдумывай факты "
                    "и явно скажи, что поиск недоступен."
                )
                system_prompt = f"{system_prompt}\n{honesty}" if system_prompt else honesty
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            content: str | list[dict] = request.prompt
            if request.role == AIRole.vision:
                content = [{"type": "text", "text": request.prompt}]
                for image in request.images:
                    if image.data is not None:
                        encoded = base64.b64encode(image.data).decode("ascii")
                        url = f"data:{image.mime_type};base64,{encoded}"
                    elif image.url:
                        url = image.url
                    else:
                        raise AIConfigurationError("Vision image is empty")
                    content.append({"type": "image_url", "image_url": {"url": url}})
            messages.append({"role": "user", "content": content})
            response = await self.client.post(
                self._endpoint("chat/completions"),
                headers=self._headers(),
                json={"model": model, "messages": messages},
            )
            data = _json(response, self.name)
            choices = data.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                raise AIProviderError(self.name, f"{self.name} returned no choices")
            message = choices[0].get("message") or {}
            text = message.get("content")
            if isinstance(text, list):
                text = "".join(
                    part.get("text", "")
                    for part in text
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
        if not isinstance(text, str) or not text.strip():
            raise AIProviderError(self.name, f"{self.name} returned no text")
        return AIResponse(
            text=text.strip(), provider=self.name, model=model, role=request.role, raw=data
        )
