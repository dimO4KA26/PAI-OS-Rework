"""Logging setup that masks configured and common secret formats."""

import logging
import re

from app.core.config import Settings, get_secret_values

REDACTED = "[REDACTED]"
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b([\w-]*(?:key|token|secret|password)[\w-]*)(\s*[:=]\s*)([^\s&,;]+)"
)
_BEARER = re.compile(r"(?i)\b(bearer|tma|telegram)(\s+)([^\s,;]+)")
_SECRET_NAME = re.compile(r"(?i)^[\w-]*(?:key|token|secret|password)[\w-]*$")


def mask_secrets(message: str, secret_values: tuple[str, ...] | None = None) -> str:
    for value in secret_values if secret_values is not None else get_secret_values():
        if value:
            message = message.replace(value, REDACTED)
    message = _BEARER.sub(lambda match: f"{match[1]}{match[2]}{REDACTED}", message)
    return _SECRET_ASSIGNMENT.sub(lambda match: f"{match[1]}{match[2]}{REDACTED}", message)


def _mask_known(message: str, secrets: tuple[str, ...]) -> str:
    for value in secrets:
        if value:
            message = message.replace(value, REDACTED)
    return message


def _mask_argument(value: object, secrets: tuple[str, ...]) -> object:
    if isinstance(value, str):
        return mask_secrets(value, secrets)
    if isinstance(value, tuple):
        return tuple(_mask_argument(item, secrets) for item in value)
    if isinstance(value, list):
        return [_mask_argument(item, secrets) for item in value]
    if isinstance(value, dict):
        return {
            key: REDACTED
            if isinstance(key, str) and _SECRET_NAME.fullmatch(key) and item not in (None, "")
            else _mask_argument(item, secrets)
            for key, item in value.items()
        }
    return value


class SecretMaskingFilter(logging.Filter):
    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__()
        self.settings = settings

    def filter(self, record: logging.LogRecord) -> bool:
        secrets = get_secret_values(self.settings)
        if record.args:
            record.msg = _mask_known(str(record.msg), secrets)
            record.args = _mask_argument(record.args, secrets)
        else:
            record.msg = mask_secrets(str(record.msg), secrets)
        if record.exc_info:
            record.exc_text = mask_secrets(
                logging.Formatter().formatException(record.exc_info), secrets
            )
        return True


def configure_logging(settings: Settings) -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    loggers = (
        root,
        logging.getLogger("uvicorn"),
        logging.getLogger("uvicorn.error"),
        logging.getLogger("uvicorn.access"),
    )
    for logger in loggers:
        for handler in logger.handlers:
            existing = next(
                (item for item in handler.filters if isinstance(item, SecretMaskingFilter)), None
            )
            if existing:
                existing.settings = settings
            else:
                handler.addFilter(SecretMaskingFilter(settings))
