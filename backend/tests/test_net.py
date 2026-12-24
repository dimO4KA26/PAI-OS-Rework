"""SSRF validation and DNS checks."""

import socket

import pytest

from app.core.net import SSRFError, async_validate_external_url, validate_external_url


def public_record(address: str = "93.184.216.34"):
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))


def test_ssrf_rejects_missing_and_private_urls():
    for url in (
        None,
        "",
        "file:///etc/passwd",
        "http://localhost",
        "http://127.0.0.1",
        "http://127.1",
        "http://2130706433",
        "http://10.0.0.1",
        "http://169.254.169.254",
        "http://[::1]",
        "http://user:password@example.com",
    ):
        with pytest.raises(SSRFError):
            validate_external_url(url)


def test_ssrf_checks_every_dns_result():
    assert (
        validate_external_url(
            "https://example.com", resolver=lambda *args, **kwargs: [public_record()]
        )
        == "https://example.com"
    )
    with pytest.raises(SSRFError):
        validate_external_url(
            "https://example.com",
            resolver=lambda *args, **kwargs: [public_record(), public_record("127.0.0.1")],
        )


@pytest.mark.asyncio
async def test_async_ssrf_wrapper(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [public_record()])
    assert await async_validate_external_url("https://example.com") == "https://example.com"
    with pytest.raises(SSRFError):
        await async_validate_external_url(None)
