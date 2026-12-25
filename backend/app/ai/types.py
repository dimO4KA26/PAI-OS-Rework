"""Shared AI request and response types."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class AIRole(StrEnum):
    text = "text"
    audio = "audio"
    vision = "vision"
    search = "search"


@dataclass(frozen=True)
class ImageInput:
    data: bytes | None = None
    mime_type: str = "image/jpeg"
    url: str | None = None


@dataclass(frozen=True)
class AIRequest:
    role: AIRole
    prompt: str = ""
    system_prompt: str | None = None
    audio: bytes | None = None
    audio_filename: str = "audio.ogg"
    audio_mime_type: str = "audio/ogg"
    # Optional transcription language hint; ``None`` means auto-detect.
    audio_language: str | None = None
    images: tuple[ImageInput, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "role", AIRole(self.role))


@dataclass(frozen=True)
class AIResponse:
    text: str
    provider: str
    model: str
    role: AIRole
    raw: dict | None = None
    # Filled in from verbose JSON when the provider reports it.
    language: str | None = None
    duration: float | None = None

    @property
    def content(self) -> str:
        return self.text


class AIProvider(Protocol):
    name: str

    async def generate(self, request: AIRequest, model: str) -> AIResponse: ...


class AIConfigurationError(RuntimeError):
    """Raised when a role has no usable provider or model configured."""


class AIProviderError(RuntimeError):
    """Provider failure with retry metadata and no secret-bearing response body."""

    def __init__(
        self,
        provider: str,
        message: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.retry_after = retry_after
        self.retryable = retryable
