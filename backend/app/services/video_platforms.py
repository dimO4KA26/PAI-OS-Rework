"""Single whitelist of supported video platforms, shared by every entry point.

The Telegram handler, the captures API (``source="video"``) and the video
pipeline all consult this module, so a platform can never be routable in
one place and rejected in another (or vice versa).
"""

from urllib.parse import urlsplit

_PLATFORM_HOSTS: dict[str, frozenset[str]] = {
    "tiktok": frozenset({"tiktok.com"}),
    "instagram": frozenset({"instagram.com"}),
    "youtube": frozenset(
        {
            "youtube.com",
            "youtu.be",
            "youtube-nocookie.com",
            "youtube.googleapis.com",
        }
    ),
}

VIDEO_HOSTS: frozenset[str] = frozenset().union(*_PLATFORM_HOSTS.values())


def _hostname(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def video_platform_for_url(url: str) -> str | None:
    """Platform name for a supported video URL, or None when not whitelisted.

    Matching is suffix-based on the registrable host (``www.`` stripped),
    so ``m.youtube.com`` and ``vt.tiktok.com`` match while look-alike hosts
    such as ``nottiktok.com`` or ``youtube.com.evil.example`` do not.
    """
    host = _hostname(url)
    if not host:
        return None
    for platform, domains in _PLATFORM_HOSTS.items():
        if any(host == domain or host.endswith(f".{domain}") for domain in domains):
            return platform
    return None


def is_supported_video_url(url: str) -> bool:
    return video_platform_for_url(url) is not None
