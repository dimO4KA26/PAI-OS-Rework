"""Automatic poster/cover lookup for entry cards (no API keys required).

Uses Wikipedia page images (posters/covers from article infoboxes, including
the English Wikipedia for film posters), Open Library covers for books, and
TVMaze images for TV series as fallbacks. All lookups are best-effort: any
network or parsing failure returns ``None`` and callers keep the emoji badge.
"""
from __future__ import annotations

import asyncio
import html as html_lib
import logging
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

logger = logging.getLogger(__name__)

USER_AGENT = "PersonalAIOS/0.2 (Telegram Mini App; automatic poster lookup)"
TIMEOUT = httpx.Timeout(6.0, connect=4.0)
TOTAL_TIMEOUT_SECONDS = 12.0

# Entry types where an automatic photo/poster makes sense. Notes, ideas,
# goals, contacts and custom entries keep their emoji badge.
AUTO_IMAGE_TYPES = frozenset(
    {
        "Movie",
        "Series",
        "Video",
        "Book",
        "Article",
        "Recipe",
        "Place",
        "Product",
        "Event",
    }
)

_IMG_SRC_RE = re.compile(r"<img\b[^>]*?\bsrc=[\"']([^\"']+)[\"']", re.IGNORECASE)
_SKIP_NAME_RE = re.compile(
    r"^(?:symbol|flag|question_book|ambox|edit-|padlock|wiki|commons|nuvola|crystal|folder|disambig|portal|text_document|oojs|emblem)",
    re.IGNORECASE,
)


def clean_title(title: str) -> str:
    """Normalize an entry title for searching."""
    t = re.sub(r"\s+", " ", (title or "").strip())
    t = re.sub(r"\s*\((?:19|20)\d{2}\)\s*$", "", t)
    t = t.strip("«»\"'“”„ ")
    return t.strip()


def extract_poster_url(html: str) -> str | None:
    """Return the first suitable Wikimedia image URL from a Wikipedia page."""
    if not html:
        return None
    for match in _IMG_SRC_RE.finditer(html):
        raw = html_lib.unescape(match.group(1)).strip()
        if not raw or raw.startswith("data:"):
            continue
        if raw.startswith("//"):
            raw = "https:" + raw
        elif raw.startswith("http://"):
            raw = "https://" + raw[len("http://") :]
        elif not raw.startswith("https://"):
            continue
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
        if host != "wikimedia.org" and not host.endswith(".wikimedia.org"):
            continue
        path = parts.path or ""
        filename = path.rsplit("/", 1)[-1]
        lower = filename.lower()
        if lower.endswith((".svg", ".svg.png", ".gif", ".ogg", ".webm")):
            continue
        if not lower.endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        if _SKIP_NAME_RE.search(filename):
            continue
        # Drop tracking query params (utm_source etc.) and fragments.
        return urlunsplit(("https", parts.netloc, path, "", ""))
    return None


def _wiki_api(lang: str) -> str:
    return f"https://{lang}.wikipedia.org/w/api.php"


async def _api_get(client: httpx.AsyncClient, lang: str, params: dict[str, Any]) -> dict[str, Any] | None:
    query = {**params, "format": "json", "formatversion": "2"}
    try:
        resp = await client.get(_wiki_api(lang), params=query)
        if resp.status_code != 200:
            return None
        data = resp.json()
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001 - best-effort lookup
        logger.debug("Wikipedia request failed (%s): %s", lang, exc)
        return None


async def _resolve_page(client: httpx.AsyncClient, lang: str, query: str) -> str | None:
    """Find an article title: exact title/redirect first, then search."""
    data = await _api_get(
        client, lang, {"action": "query", "titles": query, "redirects": "1"}
    )
    if data:
        pages = data.get("query", {}).get("pages", [])
        if pages and not pages[0].get("missing"):
            title = pages[0].get("title")
            if title:
                return str(title)
    data = await _api_get(
        client,
        lang,
        {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srnamespace": "0",
            "srlimit": "1",
        },
    )
    if data:
        results = data.get("query", {}).get("search", [])
        if results:
            title = results[0].get("title")
            if title:
                return str(title)
    return None


async def _langlink(client: httpx.AsyncClient, lang: str, title: str, to_lang: str = "en") -> str | None:
    data = await _api_get(
        client,
        lang,
        {
            "action": "query",
            "titles": title,
            "prop": "langlinks",
            "lllang": to_lang,
            "redirects": "1",
        },
    )
    if not data:
        return None
    pages = data.get("query", {}).get("pages", [])
    if not pages:
        return None
    links = pages[0].get("langlinks") or []
    if not links:
        return None
    target = links[0].get("title")
    return str(target) if target else None


async def _page_image(client: httpx.AsyncClient, lang: str, title: str) -> str | None:
    data = await _api_get(
        client,
        lang,
        {
            "action": "parse",
            "page": title,
            "prop": "text",
            "section": "0",
            "redirects": "1",
        },
    )
    if not data:
        return None
    text = (data.get("parse") or {}).get("text")
    if isinstance(text, dict):
        text = text.get("*")
    if not isinstance(text, str):
        return None
    return extract_poster_url(text)


async def _wiki_poster(client: httpx.AsyncClient, query: str) -> str | None:
    title = clean_title(query)
    if not title:
        return None
    en_title: str | None = None
    # Russian Wikipedia first (titles are usually entered in Russian), then
    # follow the interlanguage link to English Wikipedia where film posters
    # and book covers are hosted.
    ru_page = await _resolve_page(client, "ru", title)
    if ru_page:
        en_title = await _langlink(client, "ru", ru_page, "en")
        if en_title:
            image = await _page_image(client, "en", en_title)
            if image:
                return image
        image = await _page_image(client, "ru", ru_page)
        if image:
            return image
    en_page = await _resolve_page(client, "en", title)
    if en_page and en_page != en_title:
        image = await _page_image(client, "en", en_page)
        if image:
            return image
    return None


async def _openlibrary_cover(client: httpx.AsyncClient, title: str) -> str | None:
    try:
        resp = await client.get(
            "https://openlibrary.org/search.json",
            params={"title": clean_title(title), "limit": 1},
        )
        if resp.status_code != 200:
            return None
        docs = resp.json().get("docs") or []
        if not docs:
            return None
        cover_id = docs[0].get("cover_i")
        if cover_id:
            return f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg"
    except Exception as exc:  # noqa: BLE001
        logger.debug("Open Library request failed: %s", exc)
    return None


async def _tvmaze_image(client: httpx.AsyncClient, title: str) -> str | None:
    try:
        resp = await client.get(
            "https://api.tvmaze.com/search/shows",
            params={"q": clean_title(title)},
        )
        if resp.status_code != 200:
            return None
        shows = resp.json()
        if not isinstance(shows, list) or not shows:
            return None
        image = ((shows[0] or {}).get("show") or {}).get("image") or {}
        url = image.get("original") or image.get("medium")
        if isinstance(url, str) and url.startswith("https://"):
            return url
    except Exception as exc:  # noqa: BLE001
        logger.debug("TVMaze request failed: %s", exc)
    return None


async def fetch_poster(entry_type: str, title: str) -> str | None:
    """Best-effort lookup of a poster/cover image URL for an entry."""
    if entry_type not in AUTO_IMAGE_TYPES:
        return None
    if not clean_title(title):
        return None
    try:
        async with asyncio.timeout(TOTAL_TIMEOUT_SECONDS):
            async with httpx.AsyncClient(
                timeout=TIMEOUT,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                if entry_type in ("Movie", "Series", "Video"):
                    image = await _wiki_poster(client, title)
                    if image:
                        return image
                    if entry_type == "Series":
                        return await _tvmaze_image(client, title)
                    return None
                if entry_type == "Book":
                    image = await _openlibrary_cover(client, title)
                    if image:
                        return image
                    return await _wiki_poster(client, title)
                return await _wiki_poster(client, title)
    except Exception as exc:  # noqa: BLE001 - never break entry creation
        logger.info("Poster lookup failed for %s %r: %s", entry_type, title, exc)
        return None
