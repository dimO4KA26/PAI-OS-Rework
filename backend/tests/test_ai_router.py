"""Role routing, provider adapters, fallback and retry tests."""

import base64
import json
import logging
import socket

import httpx
import pytest

from app.ai import AIConfigurationError, AIProviderError, AIRequest, AIRole, AIRouter, ImageInput
from app.core.config import Settings
from app.core.net import SSRFError


def settings(**kwargs) -> Settings:
    return Settings(
        gemini_api_key="test-gemini-key",
        groq_api_key="test-groq-key",
        openrouter_api_key="test-openrouter-key",
        **kwargs,
    )


def gemini_response(text: str) -> httpx.Response:
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})


def openai_response(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


@pytest.mark.asyncio
async def test_gemini_text_role_and_provider_log(caplog):
    calls = []

    def handler(request):
        calls.append(request)
        return gemini_response("answer")

    caplog.set_level(logging.INFO, logger="app.ai.router")
    async with AIRouter(
        settings(ai_fallback_provider="none"), transport=httpx.MockTransport(handler)
    ) as router:
        response = await router.text("hello", system_prompt="be brief")
    assert response.text == response.content == "answer"
    assert response.provider == "gemini" and response.model == "gemini-flash-latest"
    assert calls[0].url.path == "/v1beta/models/gemini-flash-latest:generateContent"
    assert calls[0].headers["x-goog-api-key"] == "test-gemini-key"
    assert json.loads(calls[0].content) == {
        "contents": [{"role": "user", "parts": [{"text": "hello"}]}],
        "system_instruction": {"parts": [{"text": "be brief"}]},
    }
    assert "AI provider succeeded: gemini" in caplog.text
    assert "test-gemini-key" not in caplog.text


@pytest.mark.asyncio
async def test_429_switches_to_openrouter_free_and_logs_provider(caplog):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(429, headers={"retry-after": "12"})
        return openai_response("fallback")

    caplog.set_level(logging.INFO, logger="app.ai.router")
    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        response = await router.route("text", "hello")
    assert response.provider == "openrouter" and response.text == "fallback"
    assert response.model == "openrouter/free"
    assert len(calls) == 2
    assert calls[1].url.path == "/api/v1/chat/completions"
    assert calls[1].headers["authorization"] == "Bearer test-openrouter-key"
    assert json.loads(calls[1].content)["model"] == "openrouter/free"
    assert "AI fallback activated: openrouter" in caplog.text
    assert "AI provider succeeded: openrouter" in caplog.text
    assert "test-openrouter-key" not in caplog.text


@pytest.mark.asyncio
async def test_groq_whisper_role_sends_audio_multipart():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"text": "spoken words"})

    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        response = await router.audio(b"audio-data", audio_filename="voice.ogg")
    assert response.role == AIRole.audio and response.provider == "groq"
    assert response.model == "whisper-large-v3-turbo" and response.text == "spoken words"
    assert calls[0].url.path == "/openai/v1/audio/transcriptions"
    assert calls[0].headers["authorization"] == "Bearer test-groq-key"
    assert b"whisper-large-v3-turbo" in calls[0].content
    assert b'filename="voice.ogg"' in calls[0].content
    assert b"audio-data" in calls[0].content


@pytest.mark.asyncio
async def test_groq_whisper_is_deterministic_and_requests_verbose_json():
    """temperature=0 + verbose_json, and language is optional (auto-detect)."""
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "text": "Сегодня разберём технику тяги.",
                "language": "russian",
                "duration": 12.34,
                "segments": [],
            },
        )

    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        response = await router.audio(
            b"audio-data", audio_filename="audio.mp3", audio_mime_type="audio/mpeg"
        )
    body = calls[0].content
    assert b'name="temperature"' in body and b"\r\n\r\n0\r\n" in body
    assert b'name="response_format"' in body and b"verbose_json" in body
    assert b'name="language"' not in body  # auto-detect stays the default
    assert b'filename="audio.mp3"' in body
    assert b"Content-Type: audio/mpeg" in body
    # verbose_json fields are kept for diagnostics, the text stays usable.
    assert response.text == "Сегодня разберём технику тяги."
    assert response.language == "russian"
    assert response.duration == 12.34


@pytest.mark.asyncio
async def test_groq_whisper_forwards_optional_language_hint():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"text": "Сегодня разберём технику тяги."})

    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        response = await router.audio(
            b"audio-data",
            audio_filename="audio.mp3",
            audio_mime_type="audio/mpeg",
            audio_language="ru",
        )
    body = calls[0].content
    assert b'name="language"' in body
    assert b"\r\n\r\nru\r\n" in body
    # Plain {"text": ...} without verbose fields must not break anything.
    assert response.text == "Сегодня разберём технику тяги."
    assert response.language is None and response.duration is None


@pytest.mark.asyncio
async def test_audio_request_keeps_language_through_router_normalization():
    from app.ai import AIRequest

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"text": "ok"})

    request = AIRequest(
        role=AIRole.audio,
        audio=b"audio-data",
        audio_filename="audio.m4a",
        audio_mime_type="audio/mp4",
        audio_language="ru",
    )
    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        await router.route(request)
    body = calls[0].content
    assert b'filename="audio.m4a"' in body
    assert b"Content-Type: audio/mp4" in body
    assert b"\r\n\r\nru\r\n" in body


@pytest.mark.asyncio
async def test_gemini_vision_and_search_requests():
    calls = []

    def handler(request):
        calls.append(request)
        return gemini_response("result")

    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        vision = await router.vision("describe", [ImageInput(data=b"image", mime_type="image/png")])
        search = await router.search("find facts")
    assert vision.role == AIRole.vision and search.role == AIRole.search
    body = json.loads(calls[0].content)
    assert body["contents"][0]["parts"][1]["inline_data"] == {
        "mime_type": "image/png",
        "data": base64.b64encode(b"image").decode(),
    }
    assert json.loads(calls[1].content)["tools"] == [{"google_search": {}}]


@pytest.mark.asyncio
async def test_omniroute_url_and_role_model_are_used():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(429)
        return openai_response("omni")

    config = settings(
        ai_fallback_provider="omniroute",
        omniroute_base_url="https://omni.example/custom/v1",
        omniroute_api_key="test-omni-key",
        ai_text_fallback_model="free-model",
    )
    async with AIRouter(config, transport=httpx.MockTransport(handler)) as router:
        response = await router.generate(AIRequest(role=AIRole.text, prompt="hello"))
    assert response.provider == "omniroute" and response.model == "free-model"
    assert calls[1].url.path == "/custom/v1/chat/completions"
    assert calls[1].headers["authorization"] == "Bearer test-omni-key"


@pytest.mark.asyncio
async def test_generic_fallback_url_can_work_without_openrouter_key():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(429)
        return openai_response("generic")

    config = Settings(
        gemini_api_key="test-gemini-key",
        openrouter_api_key=None,
        ai_fallback_base_url="https://proxy.example/v1",
        ai_text_fallback_model="free-model",
    )
    async with AIRouter(config, transport=httpx.MockTransport(handler)) as router:
        response = await router.text("hello")
    assert response.provider == "openai-compatible" and response.text == "generic"
    assert calls[1].url.path == "/v1/chat/completions"
    assert "authorization" not in calls[1].headers


@pytest.mark.asyncio
async def test_search_fallback_does_not_claim_unavailable_web_access():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(429)
        return openai_response("search unavailable")

    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        response = await router.search("find facts")
    assert response.provider == "openrouter"
    messages = json.loads(calls[1].content)["messages"]
    assert "не выдумывай факты" in messages[0]["content"]
    assert "plugins" not in json.loads(calls[1].content)


@pytest.mark.asyncio
async def test_omniroute_url_is_detected_when_openrouter_key_is_absent():
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "generativelanguage.googleapis.com":
            return httpx.Response(429)
        return openai_response("omni")

    config = Settings(
        gemini_api_key="test-gemini-key",
        openrouter_api_key=None,
        omniroute_base_url="https://omni.example/v1",
        ai_fallback_model="gateway-model",
    )
    async with AIRouter(config, transport=httpx.MockTransport(handler)) as router:
        response = await router.text("hello")
    assert response.provider == "omniroute" and response.model == "gateway-model"
    assert calls[1].url.host == "omni.example"


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["text", "audio", "vision", "search"])
async def test_omniroute_never_reuses_primary_models_without_fallback_model(role):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429)

    config = Settings(
        gemini_api_key="test-gemini-key",
        groq_api_key="test-groq-key",
        openrouter_api_key=None,
        ai_fallback_provider="omniroute",
        omniroute_base_url="https://omni.example/v1",
        ai_retry_max_attempts=1,
    )
    async with AIRouter(config, transport=httpx.MockTransport(handler)) as router:
        kwargs = {"audio": b"voice"} if role == "audio" else {}
        if role == "vision":
            kwargs["images"] = [ImageInput(data=b"photo")]
        with pytest.raises(AIProviderError) as error:
            await router.route(role, "hello", **kwargs)
    assert error.value.status_code == 429
    assert len(calls) == 1 and calls[0].url.host != "omni.example"


@pytest.mark.asyncio
async def test_retry_backoff_and_retry_after_are_honored():
    attempts = 0
    delays = []

    def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, headers={"retry-after": "2"} if attempts == 1 else {})
        return gemini_response("recovered")

    async def sleep(delay):
        delays.append(delay)

    config = settings(
        ai_fallback_provider="none", ai_retry_max_attempts=3, ai_retry_backoff_seconds=0.5
    )
    async with AIRouter(config, transport=httpx.MockTransport(handler), sleep=sleep) as router:
        response = await router.text("hello")
    assert response.text == "recovered"
    assert attempts == 3 and delays == [2.0, 1.0]


@pytest.mark.asyncio
async def test_429_without_fallback_retries_and_reports_status():
    delays = []
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429)

    async def sleep(delay):
        delays.append(delay)

    config = settings(
        ai_fallback_provider="none", ai_retry_max_attempts=2, ai_retry_backoff_seconds=1
    )
    async with AIRouter(config, transport=httpx.MockTransport(handler), sleep=sleep) as router:
        with pytest.raises(AIProviderError) as error:
            await router.text("hello")
    assert error.value.status_code == 429 and error.value.retryable
    assert len(calls) == 2 and delays == [1]


@pytest.mark.asyncio
async def test_missing_primary_and_fallback_fail_closed():
    def handler(request):
        pytest.fail("No HTTP call is allowed without configured credentials")

    config = Settings(gemini_api_key=None, ai_fallback_provider="none")
    async with AIRouter(config, transport=httpx.MockTransport(handler)) as router:
        with pytest.raises(AIConfigurationError):
            await router.text("hello")


@pytest.mark.asyncio
async def test_vision_rejects_missing_and_private_urls_without_http():
    def handler(request):
        pytest.fail("Unsafe image must not be requested")

    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        with pytest.raises(SSRFError):
            await router.vision("describe", [ImageInput(url=None)])
        with pytest.raises(SSRFError):
            await router.vision("describe", [ImageInput(url="http://127.0.0.1/image")])


@pytest.mark.asyncio
async def test_image_redirects_are_validated_and_downloaded_as_bytes(monkeypatch):
    calls = []
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    def handler(request):
        calls.append(request)
        if request.url.host == "images.example":
            return httpx.Response(302, headers={"location": "https://cdn.example/image.png"})
        if request.url.host == "cdn.example":
            return httpx.Response(200, headers={"content-type": "image/png"}, content=b"image")
        return gemini_response("image description")

    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        response = await router.vision("describe", [ImageInput(url="https://images.example/start")])
    assert response.text == "image description"
    assert [request.url.host for request in calls] == [
        "images.example",
        "cdn.example",
        "generativelanguage.googleapis.com",
    ]
    assert "x-goog-api-key" not in calls[0].headers
    assert "authorization" not in calls[0].headers
    assert (
        json.loads(calls[2].content)["contents"][0]["parts"][1]["inline_data"]["data"]
        == base64.b64encode(b"image").decode()
    )


@pytest.mark.asyncio
async def test_image_redirect_to_private_host_is_rejected(monkeypatch):
    calls = []
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    def handler(request):
        calls.append(request)
        return httpx.Response(302, headers={"location": "http://127.0.0.1/private"})

    async with AIRouter(settings(), transport=httpx.MockTransport(handler)) as router:
        with pytest.raises(SSRFError):
            await router.vision("describe", [ImageInput(url="https://images.example/start")])
    assert len(calls) == 1
