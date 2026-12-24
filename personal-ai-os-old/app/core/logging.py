"""Logging configuration with automatic secret redaction."""

import logging
import sys
from collections.abc import Iterable

from app.core.security import redact_secrets


class SecretRedactingFilter(logging.Filter):
    """Logging filter that strips configured API keys and bot tokens from log records."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._secrets = tuple(s for s in secrets if s)

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg, self._secrets)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_secrets(arg, self._secrets) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_secrets(v, self._secrets) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
        return True


def configure_logging(level: str = "INFO", secrets: Iterable[str] = ()) -> None:
    """Configure root logger with concise formatting and secret redaction."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
    )
    handler.addFilter(SecretRedactingFilter(secrets))

    root.handlers.clear()
    root.addHandler(handler)

    # Reduce noise from third-party libraries (and prevent httpx URL token leakage).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("aiogram.event").setLevel(logging.INFO)
