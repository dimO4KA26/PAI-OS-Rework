"""AI package."""
from app.ai.prompts import EXTRACTION_PROMPT, INTENT_CLASSIFIER_PROMPT, SYSTEM_PROMPT
from app.ai.provider import AIProvider, OpenAICompatibleProvider, create_ai_provider
from app.ai.router import IntentRouter

__all__ = [
    "EXTRACTION_PROMPT",
    "INTENT_CLASSIFIER_PROMPT",
    "SYSTEM_PROMPT",
    "AIProvider",
    "IntentRouter",
    "OpenAICompatibleProvider",
    "create_ai_provider",
]