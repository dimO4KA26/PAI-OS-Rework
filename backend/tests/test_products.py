"""Product offers: grounded URLs only, verified prices, no invented data."""

import httpx
import pytest

from app.ai import AIConfigurationError, AIResponse, AIRole
from app.core.config import Settings
from app.core.net import validate_external_url
from app.db import session_scope
from app.db.repositories import EntryRepository, UserRepository
from app.main import create_app
from app.services.entries import EntryNotFoundError
from app.services.products import (
    ProductOfferService,
    build_candidates,
    extract_price,
    parse_grounding_chunks,
    shop_for_url,
)


def gemini_raw(*chunks):
    return {
        "candidates": [
            {
                "groundingMetadata": {
                    "groundingChunks": [
                        {"web": {"uri": uri, "title": title}} for uri, title in chunks
                    ]
                }
            }
        ]
    }


class FakeSearchRouter:
    def __init__(self, raw=None, error=None):
        self.raw = raw
        self.error = error
        self.prompts = []

    async def search(self, prompt):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        return AIResponse("цены где-то есть", "gemini", "gemini-flash", AIRole.search, self.raw)


def test_parse_grounding_chunks_reads_real_links_only():
    raw = gemini_raw(
        ("https://999.md/ru/listing/123", "Телефон — 12 999 MDL"),
        ("https://www.emag.ro/telefon/pd/abc", "Telefon 11 499,00 lei"),
    )
    raw["candidates"][0]["groundingMetadata"]["groundingChunks"].append({"not_web": True})
    chunks = parse_grounding_chunks(raw)
    assert [chunk["uri"] for chunk in chunks] == [
        "https://999.md/ru/listing/123",
        "https://www.emag.ro/telefon/pd/abc",
    ]
    assert parse_grounding_chunks("нет метаданных") == []
    assert parse_grounding_chunks({"candidates": [{"groundingMetadata": None}]}) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Телефон — 12 999 MDL", (12999.0, "MDL")),
        ("Ноутбук 11 499,00 lei", (11499.0, "MDL")),
        ("Цена: 1.299,50 MDL", (1299.5, "MDL")),
        ("Товар € 249,99", (249.99, "EUR")),
        ("Sale $25.00 only", (25.0, "USD")),
        ("Телефон без цены", None),
        ("999.md — объявления", None),
    ],
)
def test_extract_price(text, expected):
    assert extract_price(text) == expected


def test_shop_matching_and_search_links():
    assert shop_for_url("https://999.md/ru/listing/1").name == "999.md"
    assert shop_for_url("https://m.olx.md/item") is None
    assert shop_for_url("https://www.amazon.de/dp/B1").name == "amazon.de"
    assert "query=%D1%82%D0%B5%D0%BB%D0%B5%D1%84%D0%BE%D0%BD" in (
        shop_for_url("https://999.md/").search_link("телефон")
    )


def test_unverified_fill_alternates_local_shops_and_giants():
    offers = build_candidates([], query="телефон")
    assert len(offers) == 5
    flags = [shop_for_url(offer.url).giant for offer in offers]
    assert flags == [False, True, False, True, False]
    assert sum(flags) == 2
    assert all(offer.verified is False and offer.price is None for offer in offers)


def test_unverified_grounded_links_also_interleave_giants():
    chunks = parse_grounding_chunks(
        gemini_raw(
            ("https://999.md/ru/listing/1", "Телефон в наличии"),
            ("https://price.md/telefon", "Телефон в наличии"),
            ("https://darwin.md/telefon", "Телефон в наличии"),
            ("https://enter.online/telefon", "Телефон в наличии"),
            ("https://www.amazon.de/dp/B1", "Phone in stock"),
            ("https://www.emag.ro/telefon/pd/1", "Telefon in stoc"),
        )
    )
    offers = build_candidates(chunks, query="телефон")
    assert len(offers) == 5
    giants = [offer.source_name for offer in offers if shop_for_url(offer.url).giant]
    assert giants, "giants must be mixed into unverified results too"
    assert len(giants) >= 1


def test_build_candidates_marks_only_grounded_prices_as_verified():
    chunks = parse_grounding_chunks(
        gemini_raw(
            ("https://999.md/ru/listing/1", "Телефон — 12 999 MDL"),
            ("https://darwin.md/telefon", "Телефон в наличии"),
            ("https://www.amazon.de/dp/B1", "Phone 249,99 EUR"),
            ("https://evil.example/phone", "Phone 1 MDL"),
        )
    )
    offers = build_candidates(chunks, query="телефон")
    assert len(offers) == 5
    verified = {offer.source_name: offer for offer in offers if offer.verified}
    assert verified["999.md"].price == 12999.0 and verified["999.md"].currency == "MDL"
    assert verified["amazon.de"].price == 249.99
    unverified = {offer.source_name: offer for offer in offers if not offer.verified}
    assert unverified["darwin.md"].price is None
    assert all(offer.source_name != "evil.example" for offer in offers)
    assert all(offer.url for offer in offers)


@pytest.mark.asyncio
async def test_offer_search_persists_verified_offers_and_updates_entry(database):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        entry = await EntryRepository(session).create(user.id, title="Телефон", kind="product")
        entry_id = entry.id
    router = FakeSearchRouter(
        gemini_raw(
            ("https://999.md/ru/listing/1", "Телефон — 12 999 MDL"),
            ("https://www.amazon.de/dp/B1", "Phone 249,99 EUR"),
            ("https://darwin.md/telefon", "Телефон в наличии"),
        )
    )
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        result = await ProductOfferService(session, router).search_offers(entry_id, user.id)
    assert result.ai_used is True
    assert len(result.offers) == 5
    verified = [offer for offer in result.offers if offer.verified]
    assert [offer.price for offer in verified] == [12999.0, 249.99]
    assert verified[0].source_name == "999.md"
    async with session_scope(database) as session:
        offers = await ProductOfferService(session).list_offers(entry_id, user.id)
        assert len(offers) == 5
        assert offers[0].verified is True and offers[0].checked_at is not None
        entry = await EntryRepository(session).get(entry_id, user.id)
        assert entry.metadata_json["price"] == 12999.0
        assert entry.metadata_json["currency"] == "MDL"
        assert entry.metadata_json["offers_status"] == "verified_prices"


@pytest.mark.asyncio
async def test_ai_text_prices_without_grounding_are_not_trusted(database):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        entry = await EntryRepository(session).create(user.id, title="Телефон", kind="product")
        entry_id = entry.id
    router = FakeSearchRouter(raw=None)  # model says it found prices, but no grounding chunks
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        result = await ProductOfferService(session, router).search_offers(entry_id, user.id)
    assert result.ai_used is True
    assert len(result.offers) == 5
    assert all(offer.verified is False and offer.price is None for offer in result.offers)
    assert all(shop_for_url(offer.url) is not None for offer in result.offers)
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        entry = await EntryRepository(session).get(entry_id, user.id)
        assert "price" not in entry.metadata_json
        assert entry.metadata_json["offers_status"] == "search_links_only"


@pytest.mark.asyncio
async def test_unsafe_grounding_url_is_rejected(database):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        entry = await EntryRepository(session).create(user.id, title="Телефон", kind="product")
        entry_id = entry.id
    router = FakeSearchRouter(
        gemini_raw(
            ("http://127.0.0.1:8000/999.md", "Телефон — 1 MDL"),
            ("http://[::1]/admin", "Телефон — 2 MDL"),
            ("file:///etc/passwd", "Телефон — 3 MDL"),
        )
    )
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        result = await ProductOfferService(session, router).search_offers(entry_id, user.id)
    assert all("127.0.0.1" not in offer.url for offer in result.offers)
    assert all("passwd" not in offer.url for offer in result.offers)
    assert all(offer.verified is False for offer in result.offers)
    assert all(shop_for_url(offer.url) is not None for offer in result.offers)


@pytest.mark.asyncio
async def test_offers_api_search_and_list(database, sign_init_data):
    app = create_app(Settings(telegram_bot_token="bot-token", owner_telegram_id=123), database)
    headers = {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        created = await client.post(
            "/api/v1/entries", json={"kind": "product", "title": "Телефон"}, headers=headers
        )
        entry_id = created.json()["id"]
        app.state.ai_router = FakeSearchRouter(
            gemini_raw(("https://999.md/ru/listing/1", "Телефон — 12 999 MDL"))
        )
        searched = await client.post(f"/api/v1/entries/{entry_id}/offers/search", headers=headers)
        assert searched.status_code == 200, searched.text
        body = searched.json()
        assert body["ai_used"] is True and len(body["offers"]) == 5
        assert body["offers"][0]["verified"] is True
        assert body["offers"][0]["price"] == 12999.0
        listed = await client.get(f"/api/v1/entries/{entry_id}/offers", headers=headers)
        assert len(listed.json()) == 5

        video = await client.post(
            "/api/v1/entries", json={"kind": "video", "title": "Клип"}, headers=headers
        )
        wrong_kind = await client.post(
            f"/api/v1/entries/{video.json()['id']}/offers/search", headers=headers
        )
        assert wrong_kind.status_code == 422


@pytest.mark.asyncio
async def test_ai_failure_degrades_to_search_links(database):
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        entry = await EntryRepository(session).create(user.id, title="Телефон", kind="product")
        entry_id = entry.id
    router = FakeSearchRouter(error=AIConfigurationError("Search provider is not configured"))
    async with session_scope(database) as session:
        user = await UserRepository(session).get_or_create(123)
        result = await ProductOfferService(session, router).search_offers(entry_id, user.id)
    assert result.ai_used is False
    assert len(result.offers) == 5
    assert all(offer.price is None and offer.verified is False for offer in result.offers)
    assert result.offers[0].source_name == "999.md"


@pytest.mark.asyncio
async def test_unknown_entry_raises_and_default_validator_rejects_private_ip(database):
    async with session_scope(database) as session:
        with pytest.raises(EntryNotFoundError):
            await ProductOfferService(session).list_offers(9999, 1)
    with pytest.raises(ValueError):
        validate_external_url("http://127.0.0.1:8000/999.md")
    with pytest.raises(ValueError):
        validate_external_url("http://169.254.169.254/latest/meta-data/")
