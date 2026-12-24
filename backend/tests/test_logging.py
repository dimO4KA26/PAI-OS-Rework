"""Secret masking without breaking logging formatters."""

import logging

from uvicorn.logging import AccessFormatter

from app.core.config import Settings
from app.core.logging import SecretMaskingFilter


def test_masking_preserves_uvicorn_access_arguments():
    settings = Settings(ai_fallback_api_key="fallback-secret")
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1234", "GET", "/api?token=private&key=fallback-secret", "1.1", 200),
        None,
    )
    assert SecretMaskingFilter(settings).filter(record)
    assert len(record.args) == 5
    formatter = AccessFormatter(
        '%(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False
    )
    message = formatter.format(record)
    assert "private" not in message and "fallback-secret" not in message
    assert "[REDACTED]" in message and "200" in message


def test_masking_preserves_standard_placeholders_and_nested_values():
    settings = Settings(ai_fallback_api_key="fallback-secret")
    record = logging.LogRecord(
        "app.test",
        logging.INFO,
        __file__,
        1,
        "token=%s payload=%s",
        ("fallback-secret", {"password": "private"}),
        None,
    )
    assert SecretMaskingFilter(settings).filter(record)
    message = logging.Formatter("%(message)s").format(record)
    assert "fallback-secret" not in message and "private" not in message
    assert message.count("[REDACTED]") == 2
