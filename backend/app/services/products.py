"""Moldova product offers: grounded links only, never invented prices."""

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote_plus, urlsplit

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import AIConfigurationError, AIProviderError, AIRouter
from app.core.logging import mask_secrets
from app.core.net import SSRFError, async_validate_external_url
from app.core.time import utc_now
from app.db.models import Entry, ProductOffer
from app.db.repositories import EntryRepository
from app.services.entries import EntryNotFoundError, EntryValidationError

logger = logging.getLogger(__name__)

MAX_OFFERS = 5


@dataclass(frozen=True)
class Shop:
    name: str
    domain: str
    search_url: str
    giant: bool = False

    def search_link(self, query: str) -> str:
        return self.search_url.format(query=quote_plus(query))


# Moldova-first shops plus the big international marketplaces.
SHOPS: tuple[Shop, ...] = (
    Shop("999.md", "999.md", "https://999.md/ru/search?query={query}"),
    Shop("price.md", "price.md", "https://price.md/ro/search?query={query}"),
    Shop("darwin.md", "darwin.md", "https://darwin.md/search?query={query}"),
    Shop("enter.online", "enter.online", "https://enter.online/search?search={query}"),
    Shop("bomba.md", "bomba.md", "https://bomba.md/search?query={query}"),
    Shop("ultra.md", "ultra.md", "https://ultra.md/search?query={query}"),
    Shop("cactus.md", "cactus.md", "https://cactus.md/search?query={query}"),
    Shop("maximum.md", "maximum.md", "https://maximum.md/search?query={query}"),
    Shop("pandashop.md", "pandashop.md", "https://pandashop.md/search?query={query}"),
    Shop("rozetka.md", "rozetka.md", "https://rozetka.md/search?query={query}"),
    Shop("emag.ro", "emag.ro", "https://www.emag.ro/search/{query}", giant=True),
    Shop("amazon.de", "amazon.de", "https://www.amazon.de/s?k={query}", giant=True),
    Shop(
        "aliexpress.com",
        "aliexpress.com",
        "https://www.aliexpress.com/w/wholesale-{query}.html",
        giant=True,
    ),
)

_CURRENCY_ALIASES = {
    "mdl": "MDL",
    "lei": "MDL",
    "лей": "MDL",
    "леев": "MDL",
    "eur": "EUR",
    "€": "EUR",
    "usd": "USD",
    "$": "USD",
}
_PRICE_RE = re.compile(
    r"(?P<num>\d[\d\s\u00a0\u202f.,]*)\s*(?P<cur>MDL|lei|лей|леев|EUR|€|USD|\$)",
    re.IGNORECASE,
)
_PRICE_SYMBOL_RE = re.compile(r"(?P<cur>€|\$)\s*(?P<num>\d[\d\s\u00a0\u202f.,]*\d|\d)")

SEARCH_PROMPT = (
    "Найди в интернете этот товар в магазинах Молдовы и у крупных маркетплейсов. "
    "Площадки: 999.md, price.md, enter.online, darwin.md, bomba.md, ultra.md, cactus.md, "
    "maximum.md, pandashop.md, rozetka.md, emag.ro, amazon.de, aliexpress.com. "
    "Верни короткий список ссылок на реальные страницы товара и цену, если она реально "
    "видна в результатах поиска. Не придумывай ссылки, цены и названия магазинов. "
    "Если цену подтвердить нельзя — просто не указывай её."
)


@dataclass(frozen=True)
class OfferCandidate:
    source_name: str
    url: str
    price: float | None = None
    currency: str | None = None
    verified: bool = False
    title: str | None = None


@dataclass
class OfferSearchResult:
    query: str
    offers: list[OfferCandidate]
    ai_used: bool
    checked_at: datetime


def search_prompt(query: str) -> str:
    return f"{SEARCH_PROMPT}Товар: {query}. "


def _host(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def shop_for_url(url: str) -> Shop | None:
    host = _host(url)
    if not host:
        return None
    for shop in SHOPS:
        if host == shop.domain or host.endswith(f".{shop.domain}"):
            return shop
    return None


def parse_grounding_chunks(raw: object) -> list[dict]:
    """Extract real ``groundingMetadata.groundingChunks`` web links from a Gemini reply."""
    if not isinstance(raw, dict):
        return []
    chunks: list[dict] = []
    for candidate in raw.get("candidates") or []:
        if not isinstance(candidate, dict):
            continue
        metadata = candidate.get("groundingMetadata") or candidate.get("grounding_metadata") or {}
        if not isinstance(metadata, dict):
            continue
        for chunk in metadata.get("groundingChunks") or metadata.get("grounding_chunks") or []:
            web = chunk.get("web") if isinstance(chunk, dict) else None
            if not isinstance(web, dict):
                continue
            uri = web.get("uri") or web.get("url")
            title = web.get("title")
            if isinstance(uri, str) and uri.strip():
                chunks.append(
                    {
                        "uri": uri.strip(),
                        "title": title.strip() if isinstance(title, str) else "",
                    }
                )
    return chunks


def _parse_number(token: str) -> float | None:
    clean = re.sub(r"[\s\u00a0\u202f]", "", token).strip(".,")
    if not clean or not any(character.isdigit() for character in clean):
        return None
    if "," in clean and "." in clean:
        if clean.rfind(",") > clean.rfind("."):
            clean = clean.replace(".", "").replace(",", ".")
        else:
            clean = clean.replace(",", "")
    elif "," in clean:
        head, _, tail = clean.rpartition(",")
        clean = f"{head}.{tail}" if len(tail) <= 2 else clean.replace(",", "")
    elif "." in clean:
        head, _, tail = clean.rpartition(".")
        clean = clean if len(tail) <= 2 else clean.replace(".", "")
    try:
        value = float(clean)
    except ValueError:
        return None
    return value if 0 < value < 1_000_000_000 else None


def extract_price(text: str) -> tuple[float, str] | None:
    """Read a price only from grounded text (e.g. a search-result page title)."""
    if not isinstance(text, str) or not text:
        return None
    match = _PRICE_RE.search(text) or _PRICE_SYMBOL_RE.search(text)
    if match is None:
        return None
    price = _parse_number(match.group("num"))
    currency = _CURRENCY_ALIASES.get(match.group("cur").strip().lower())
    if price is None or currency is None:
        return None
    return price, currency


def _sort_key(offer: OfferCandidate) -> tuple[int, float]:
    return (0 if offer.currency == "MDL" else 1, offer.price or 0.0)


def _is_giant(offer: OfferCandidate) -> bool:
    shop = shop_for_url(offer.url)
    return bool(shop and shop.giant)


def _alternate(local: list, giants: list):
    """Yield local items and giants one by one, always starting with a local one."""
    index = 0
    while index < len(local) or index < len(giants):
        if index < len(local):
            yield local[index]
        if index < len(giants):
            yield giants[index]
        index += 1


def _interleave(offers: list[OfferCandidate]) -> list[OfferCandidate]:
    return list(
        _alternate(
            [offer for offer in offers if not _is_giant(offer)],
            [offer for offer in offers if _is_giant(offer)],
        )
    )


def _pick(offers: list[OfferCandidate]) -> list[OfferCandidate]:
    """Cheapest verified offers first, mixing local Moldova shops with giants."""
    verified = sorted((offer for offer in offers if offer.verified), key=_sort_key)
    unverified = [offer for offer in offers if not offer.verified]
    picked: list[OfferCandidate] = []
    for offer in _interleave(verified):
        if len(picked) >= MAX_OFFERS:
            break
        picked.append(offer)
    for offer in _interleave(unverified):
        if len(picked) >= MAX_OFFERS:
            break
        picked.append(offer)
    return picked


def build_candidates(
    chunks: list[dict],
    *,
    query: str,
    checked_at: datetime | None = None,
) -> list[OfferCandidate]:
    """Turn grounded chunks into candidates; everything unverified keeps ``price=None``."""
    del checked_at  # kept for symmetry with the persistence layer
    by_shop: dict[str, list[OfferCandidate]] = {}
    for chunk in chunks:
        url = chunk.get("uri") if isinstance(chunk, dict) else None
        title = chunk.get("title") if isinstance(chunk, dict) else ""
        if not isinstance(url, str):
            continue
        shop = shop_for_url(url)
        if shop is None:
            continue
        price = extract_price(title) if isinstance(title, str) else None
        candidate = OfferCandidate(source_name=shop.name, url=url, title=title or None)
        if price is not None:
            candidate = OfferCandidate(
                source_name=shop.name,
                url=url,
                price=price[0],
                currency=price[1],
                verified=True,
                title=title or None,
            )
        by_shop.setdefault(shop.domain, []).append(candidate)
    offers: list[OfferCandidate] = []
    for items in by_shop.values():
        verified = sorted((item for item in items if item.verified), key=_sort_key)
        offers.append(verified[0] if verified else items[0])
    picked = _pick(offers)
    present = {_host(offer.url) for offer in picked}
    missing = [shop for shop in SHOPS if shop.domain not in present]
    for shop in _alternate(
        [shop for shop in missing if not shop.giant],
        [shop for shop in missing if shop.giant],
    ):
        if len(picked) >= MAX_OFFERS:
            break
        picked.append(
            OfferCandidate(
                source_name=shop.name,
                url=shop.search_link(query),
                verified=False,
            )
        )
    return picked[:MAX_OFFERS]


class ProductOfferService:
    def __init__(
        self,
        session: AsyncSession,
        router: AIRouter | None = None,
        *,
        url_validator=async_validate_external_url,
    ) -> None:
        self.session = session
        self.router = router
        self.url_validator = url_validator

    async def _entry(self, entry_id: int, user_id: int) -> Entry:
        entry = await EntryRepository(self.session).get(entry_id, user_id)
        if entry is None:
            raise EntryNotFoundError(f"Entry {entry_id} not found")
        return entry

    async def list_offers(self, entry_id: int, user_id: int) -> list[ProductOffer]:
        await self._entry(entry_id, user_id)
        result = await self.session.scalars(
            select(ProductOffer)
            .where(ProductOffer.entry_id == entry_id)
            .order_by(ProductOffer.verified.desc(), ProductOffer.price.asc(), ProductOffer.id)
        )
        return list(result.all())

    async def _safe_grounding(self, chunks: list[dict]) -> list[dict]:
        safe: list[dict] = []
        for chunk in chunks:
            url = chunk.get("uri")
            if not isinstance(url, str):
                continue
            try:
                await self.url_validator(url)
            except (SSRFError, ValueError) as exc:
                logger.warning("Rejected offer URL: %s", type(exc).__name__)
                continue
            safe.append(chunk)
        return safe

    async def search_offers(self, entry_id: int, user_id: int) -> OfferSearchResult:
        entry = await self._entry(entry_id, user_id)
        if entry.kind != "product":
            raise EntryValidationError("Only product entries can search for offers")
        query = (entry.title or "").strip()
        if not query:
            raise ValueError("Product title is required to search offers")
        checked_at = utc_now()
        chunks: list[dict] = []
        ai_used = False
        if self.router is not None:
            try:
                response = await self.router.search(search_prompt(query))
            except (AIConfigurationError, AIProviderError) as exc:
                logger.warning("Offer search AI unavailable: %s", mask_secrets(str(exc)))
            else:
                ai_used = True
                chunks = await self._safe_grounding(parse_grounding_chunks(response.raw))
        offers = build_candidates(chunks, query=query, checked_at=checked_at)
        await self.session.execute(delete(ProductOffer).where(ProductOffer.entry_id == entry.id))
        rows = [
            ProductOffer(
                entry_id=entry.id,
                price=offer.price,
                currency=offer.currency,
                source_name=offer.source_name,
                url=offer.url,
                checked_at=checked_at,
                verified=offer.verified,
            )
            for offer in offers
        ]
        self.session.add_all(rows)
        metadata = dict(entry.metadata_json or {})
        verified = sorted(
            (offer for offer in offers if offer.verified and offer.price is not None),
            key=_sort_key,
        )
        if verified:
            metadata["price"] = verified[0].price
            metadata["currency"] = verified[0].currency
        metadata["offers_checked_at"] = checked_at.isoformat()
        metadata["offers_status"] = "verified_prices" if verified else "search_links_only"
        entry.metadata_json = metadata
        await self.session.flush()
        return OfferSearchResult(query=query, offers=offers, ai_used=ai_used, checked_at=checked_at)
