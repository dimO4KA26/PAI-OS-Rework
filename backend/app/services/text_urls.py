"""URL extraction from free-form text (shared by the bot and the captures API)."""

import re

URL_RE = re.compile(r"https?://[^\s<>\"'\x00]+", re.IGNORECASE)
TRAILING_PUNCTUATION = ".,!?;:)]}\"'»"


def extract_urls(text: str) -> list[str]:
    """Return the URLs contained in free-form text, in order of appearance."""
    result: list[str] = []
    for match in URL_RE.findall(text or ""):
        url = match.rstrip(TRAILING_PUNCTUATION)
        if url and url not in result:
            result.append(url)
    return result
