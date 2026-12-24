"""SSRF validation for external HTTP(S) URLs."""

import asyncio
import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit


class SSRFError(ValueError):
    """Raised when a URL is unsafe to request."""


_PRIVATE_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".invalid")
_PRIVATE_HOSTS = {"localhost", "metadata.google.internal", "metadata.azure.internal"}


def _public_ip(address: str) -> None:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError as exc:
        raise SSRFError("URL host resolved to an invalid IP address") from exc
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or (isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"))
    ):
        raise SSRFError("URL host resolves to a non-public address")


def _parse_url(url: str | None) -> tuple[str, str, int]:
    if not isinstance(url, str) or not url.strip():
        raise SSRFError("URL is required")
    if len(url) > 2048:
        raise SSRFError("URL is too long")
    try:
        parsed = urlsplit(url.strip())
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise SSRFError("Malformed URL") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not host:
        raise SSRFError("Only public HTTP(S) URLs are allowed")
    if parsed.username is not None or parsed.password is not None:
        raise SSRFError("URL credentials are not allowed")
    if "%" in host:
        raise SSRFError("Scoped or encoded hosts are not allowed")
    host = host.rstrip(".").lower()
    if not host or host in _PRIVATE_HOSTS or host.endswith(_PRIVATE_SUFFIXES):
        raise SSRFError("Local hostnames are not allowed")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise SSRFError("Invalid URL hostname") from exc
    return parsed.geturl(), host, port or (443 if parsed.scheme.lower() == "https" else 80)


def validate_external_url(
    url: str | None,
    *,
    resolver: Callable[..., list[tuple]] | None = None,
) -> str:
    """Validate syntax and every DNS result; use the async wrapper in async code."""
    normalized, host, port = _parse_url(url)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        literal = False
    else:
        literal = True
    if literal:
        _public_ip(host)
        return normalized
    try:
        legacy_ipv4 = socket.inet_aton(host)
    except OSError:
        legacy_ipv4 = None
    if legacy_ipv4 is not None:
        _public_ip(socket.inet_ntoa(legacy_ipv4))
        return normalized
    try:
        records = (resolver or socket.getaddrinfo)(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SSRFError("URL hostname could not be resolved") from exc
    if not records:
        raise SSRFError("URL hostname did not resolve")
    for record in records:
        _public_ip(record[4][0])
    return normalized


async def async_validate_external_url(url: str | None) -> str:
    return await asyncio.to_thread(validate_external_url, url)


# Convenient names for callers that prefer assertion-style validation.
assert_safe_url = validate_external_url
validate_url = validate_external_url
ensure_safe_url = async_validate_external_url
