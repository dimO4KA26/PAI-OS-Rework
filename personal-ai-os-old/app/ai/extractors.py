"""URL content extraction and metadata parsing."""
from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


async def fetch_url_metadata(url: str) -> dict[str, Any]:
    """
    Fetch URL and extract metadata (Open Graph, Twitter Cards, JSON-LD, etc.).
    Returns structured metadata dict.
    """
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; PersonalAIOS/1.0)"})
            resp.raise_for_status()
            html = resp.text
            final_url = str(resp.url)
    except (httpx.RequestError, httpx.HTTPStatusError) as e:
        logger.error("Failed to fetch URL %s: %s", url, e)
        return {"url": url, "error": str(e)}

    soup = BeautifulSoup(html, "html.parser")

    # Remove unwanted elements
    for elem in soup(["script", "style", "nav", "footer", "aside", "header", "noscript"]):
        elem.decompose()

    metadata = {
        "url": final_url,
        "domain": urlparse(final_url).netloc,
        "title": None,
        "description": None,
        "image": None,
        "type": None,
        "site_name": None,
        "author": None,
        "published_time": None,
        "tags": [],
        "price": None,
        "currency": None,
        "availability": None,
        "rating": None,
        "duration": None,
        "json_ld": [],
    }

    # 1. Open Graph tags
    for meta in soup.find_all("meta", property=re.compile(r"^og:")):
        prop = meta.get("property", "").replace("og:", "")
        content = meta.get("content")
        if content:
            if prop == "title":
                metadata["title"] = content
            elif prop == "description":
                metadata["description"] = content
            elif prop == "image":
                metadata["image"] = content
            elif prop == "type":
                metadata["type"] = content
            elif prop == "site_name":
                metadata["site_name"] = content

    # 2. Twitter Cards
    for meta in soup.find_all("meta", attrs={"name": re.compile(r"^twitter:")}):
        name = meta.get("name", "").replace("twitter:", "")
        content = meta.get("content")
        if content:
            if name == "title" and not metadata["title"]:
                metadata["title"] = content
            elif name == "description" and not metadata["description"]:
                metadata["description"] = content
            elif name == "image" and not metadata["image"]:
                metadata["image"] = content
            elif name == "card":
                metadata["twitter_card"] = content

    # 3. Standard meta tags
    for meta in soup.find_all("meta"):
        name = meta.get("name") or meta.get("property")
        content = meta.get("content")
        if not name or not content:
            continue
        name = name.lower()
        if name == "description" and not metadata["description"]:
            metadata["description"] = content
        elif name == "author" and not metadata["author"]:
            metadata["author"] = content
        elif name == "keywords":
            metadata["tags"] = [t.strip() for t in content.split(",") if t.strip()]
        elif name in ("article:published_time", "pubdate", "date"):
            metadata["published_time"] = content

    # 4. JSON-LD structured data
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            import json
            data = json.loads(script.string or "{}")
            metadata["json_ld"].append(data)
            _extract_json_ld(data, metadata)
        except (json.JSONDecodeError, AttributeError) as e:
            logger.debug("Failed to parse JSON-LD: %s", e)

    # 5. Fallback: <title> tag
    if not metadata["title"] and soup.title:
        metadata["title"] = soup.title.string.strip() if soup.title.string else None

    # 6. Fallback: first h1
    if not metadata["title"]:
        h1 = soup.find("h1")
        if h1:
            metadata["title"] = h1.get_text(strip=True)

    # 7. Fallback: first paragraph for description
    if not metadata["description"]:
        p = soup.find("p")
        if p:
            metadata["description"] = p.get_text(strip=True)[:300]

    # 8. Price extraction (common patterns)
    if not metadata["price"]:
        metadata["price"], metadata["currency"] = _extract_price(soup)

    return metadata


def _extract_json_ld(data: dict | list, metadata: dict) -> None:
    """Extract useful fields from JSON-LD."""
    if isinstance(data, list):
        for item in data:
            _extract_json_ld(item, metadata)
        return

    if not isinstance(data, dict):
        return

    # @type can be string or array
    types = data.get("@type")
    if isinstance(types, str):
        types = [types]
    elif not isinstance(types, list):
        types = []

    # Product
    if "Product" in types or "Product" in str(types):
        metadata["type"] = "Product"
        if "name" in data and not metadata["title"]:
            metadata["title"] = data["name"]
        if "description" in data and not metadata["description"]:
            metadata["description"] = data["description"]
        if "image" in data and not metadata["image"]:
            img = data["image"]
            metadata["image"] = img[0] if isinstance(img, list) else img
        if "offers" in data:
            offers = data["offers"]
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            if isinstance(offers, dict):
                metadata["price"] = offers.get("price")
                metadata["currency"] = offers.get("priceCurrency")
                metadata["availability"] = offers.get("availability")

    # Article / BlogPosting
    if any(t in types for t in ["Article", "BlogPosting", "NewsArticle"]):
        metadata["type"] = "Article"
        if "headline" in data and not metadata["title"]:
            metadata["title"] = data["headline"]
        if "author" in data:
            author = data["author"]
            if isinstance(author, dict):
                metadata["author"] = author.get("name")
            elif isinstance(author, list) and author:
                metadata["author"] = author[0].get("name") if isinstance(author[0], dict) else str(author[0])
        if "datePublished" in data:
            metadata["published_time"] = data["datePublished"]

    # VideoObject
    if "VideoObject" in types:
        metadata["type"] = "Video"
        if "name" in data and not metadata["title"]:
            metadata["title"] = data["name"]
        if "duration" in data:
            metadata["duration"] = data["duration"]

    # Recipe
    if "Recipe" in types:
        metadata["type"] = "Recipe"
        if "name" in data and not metadata["title"]:
            metadata["title"] = data["name"]
        if "recipeIngredient" in data:
            metadata["ingredients"] = data["recipeIngredient"]
        if "recipeInstructions" in data:
            instructions = data["recipeInstructions"]
            if isinstance(instructions, list):
                metadata["instructions"] = [
                    step.get("text") if isinstance(step, dict) else str(step)
                    for step in instructions
                ]

    # Place / LocalBusiness
    if any(t in types for t in ["Place", "LocalBusiness", "Restaurant", "Hotel"]):
        metadata["type"] = "Place"
        if "name" in data and not metadata["title"]:
            metadata["title"] = data["name"]
        if "address" in data:
            addr = data["address"]
            if isinstance(addr, dict):
                metadata["address"] = ", ".join(filter(None, [
                    addr.get("streetAddress"),
                    addr.get("addressLocality"),
                    addr.get("addressRegion"),
                    addr.get("postalCode"),
                    addr.get("addressCountry"),
                ]))

    # Movie / TVSeries
    if "Movie" in types:
        metadata["type"] = "Movie"
    if "TVSeries" in types:
        metadata["type"] = "Series"


def _extract_price(soup: BeautifulSoup) -> tuple[float | None, str | None]:
    """Try to extract price from page text/meta."""
    # Common price meta tags
    for meta in soup.find_all("meta", property=re.compile(r"(price|amount)")):
        content = meta.get("content")
        if content:
            match = re.search(r"[\d\s,.]+", content.replace(",", "."))
            if match:
                try:
                    price = float(match.group().replace(" ", "").replace(",", "."))
                    currency = _detect_currency(content)
                    return price, currency
                except ValueError:
                    pass

    # Text-based price patterns
    text = soup.get_text()
    # Pattern: $1,234.99 or 1 234,99 € or 1234 руб
    price_patterns = [
        r"[\$€£¥]\s*([\d\s,.]+)",
        r"([\d\s,.]+)\s*(?:руб|руб\.|₽|EUR|USD|RUB|BYN|KZT)",
        r"price[:\s]*[\$€£¥]?\s*([\d\s,.]+)",
    ]

    for pattern in price_patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            try:
                price_str = match.group(1).replace(" ", "").replace(",", ".")
                price = float(price_str)
                currency = _detect_currency(match.group(0))
                return price, currency
            except ValueError:
                continue

    return None, None


def _detect_currency(text: str) -> str:
    """Detect currency from text."""
    text = text.upper()
    if any(s in text for s in ["$", "USD", "ДОЛЛ"]):
        return "USD"
    if any(s in text for s in ["€", "EUR", "ЕВРО"]):
        return "EUR"
    if any(s in text for s in ["₽", "РУБ", "RUB", "BYN", "БЫНР"]):
        return "RUB"
    if "KZT" in text or "ТЕНГЕ" in text:
        return "KZT"
    return "USD"


async def get_page_text(url: str, max_chars: int = 8000) -> str | None:
    """Fetch page and return clean text content."""
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            html = resp.text
    except (httpx.RequestError, httpx.HTTPStatusError) as e:
        logger.error("Failed to fetch page text for %s: %s", url, e)
        return None

    soup = BeautifulSoup(html, "html.parser")

    # Remove unwanted
    for elem in soup(["script", "style", "nav", "footer", "aside", "header", "noscript", "iframe"]):
        elem.decompose()

    # Get main content
    main = soup.find("main") or soup.find("article") or soup.find("div", class_=re.compile(r"(content|main|post|article)"))
    if main:
        text = main.get_text(separator="\n", strip=True)
    else:
        text = soup.get_text(separator="\n", strip=True)

    # Clean up
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    text = "\n".join(lines)

    return text[:max_chars]


def classify_url_type(metadata: dict[str, Any], text: str | None = None) -> str:
    """Classify URL content type based on metadata and text."""
    url_type = metadata.get("type", "").lower()
    domain = metadata.get("domain", "").lower()

    # Explicit types from metadata
    if url_type in ("article", "blogposting", "newsarticle"):
        return "Article"
    if url_type == "product":
        return "Product"
    if url_type in ("videoobject", "video"):
        return "Video"
    if url_type == "recipe":
        return "Recipe"
    if url_type in ("place", "localbusiness", "restaurant", "hotel"):
        return "Place"
    if url_type == "movie":
        return "Movie"
    if url_type in ("tvseries", "tvshow"):
        return "Series"

    # Domain-based heuristics
    if any(d in domain for d in ["youtube.com", "youtu.be", "vimeo.com", "twitch.tv", "tiktok.com", "instagram.com/reel"]):
        return "Video"
    if any(d in domain for d in ["amazon.", "ebay.", "aliexpress.", "ozon.", "wildberries.", "lamoda."]):
        return "Product"
    if any(d in domain for d in ["imdb.com", "kinopoisk.ru", "letterboxd.com"]):
        return "Movie"
    if any(d in domain for d in ["github.com", "gitlab.com", "bitbucket.org"]):
        return "Article"  # Could be code repo
    if any(d in domain for d in ["medium.com", "habr.com", "vc.ru", "dev.to", "substack.com", "telegraph."]):
        return "Article"
    if any(d in domain for d in ["wikipedia.org", "wiki."]):
        return "Article"

    # Text-based hints
    if text:
        text_lower = text.lower()
        if any(w in text_lower for w in ["ingredients", "инструкции", "ингредиенты", "приготовление", "рецепт"]):
            return "Recipe"
        if any(w in text_lower for w in ["price", "цена", "buy", "купить", "корзина", "товар"]):
            return "Product"

    return "Article"  # Default