"""Base entries: CRUD, category/status filters, FTS isolation and TMDB enrichment."""

import httpx
import pytest
from sqlalchemy import select

from app.core.config import Settings
from app.db import Entry, session_scope
from app.db.repositories import EntryRepository, UserRepository
from app.main import create_app
from app.services.tmdb import MovieDetails, TMDBError


def make_app(database, **overrides):
    settings = Settings(telegram_bot_token="bot-token", owner_telegram_id=123, **overrides)
    return create_app(settings, database)


def owner_headers(sign_init_data):
    return {"X-Telegram-Init-Data": sign_init_data("bot-token", 123)}


def client_for(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


class FakeTMDB:
    def __init__(self, details=None, *, configured=True, error=None):
        self.details = details
        self._configured = configured
        self.error = error
        self.calls = []

    @property
    def configured(self):
        return self._configured

    async def search_movie(self, query, year=None):
        self.calls.append((query, year))
        if self.error:
            raise self.error
        return self.details


DETAILS = MovieDetails(
    tmdb_id=603,
    title="Матрица",
    year=1999,
    overview="Хакер узнаёт правду о мире.",
    poster_url="https://image.tmdb.org/t/p/w500/poster.jpg",
    genres=("Боевик", "Фантастика"),
    vote_average=8.2,
    vote_count=25000,
)


@pytest.mark.asyncio
async def test_entry_crud_and_soft_delete(database, sign_init_data):
    app = make_app(database)
    async with client_for(app) as client:
        created = await client.post(
            "/api/v1/entries",
            json={"kind": "movie", "title": "Матрица", "content": "пересмотреть"},
            headers=owner_headers(sign_init_data),
        )
        assert created.status_code == 201, created.text
        entry = created.json()
        assert entry["kind"] == "movie" and entry["status"] == "want"
        entry_id = entry["id"]

        fetched = await client.get(
            f"/api/v1/entries/{entry_id}", headers=owner_headers(sign_init_data)
        )
        assert fetched.status_code == 200 and fetched.json()["title"] == "Матрица"

        patched = await client.patch(
            f"/api/v1/entries/{entry_id}",
            json={"status": "watched", "rating": 9, "note": "сильная"},
            headers=owner_headers(sign_init_data),
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert (body["status"], body["rating"], body["note"]) == ("watched", 9, "сильная")

        bad = await client.patch(
            f"/api/v1/entries/{entry_id}",
            json={"rating": 11},
            headers=owner_headers(sign_init_data),
        )
        assert bad.status_code == 422

        deleted = await client.delete(
            f"/api/v1/entries/{entry_id}", headers=owner_headers(sign_init_data)
        )
        assert deleted.status_code == 204
        assert (
            await client.get(f"/api/v1/entries/{entry_id}", headers=owner_headers(sign_init_data))
        ).status_code == 404
    async with session_scope(database) as session:
        row = await session.get(Entry, entry_id)
        assert row.deleted_at is not None


@pytest.mark.asyncio
async def test_category_status_filters_and_user_isolation(database, sign_init_data):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        other = await UserRepository(session).get_or_create(456)
        repository = EntryRepository(session)
        video = await repository.create(owner.id, title="Видео", kind="video")
        await repository.create(
            owner.id, title="Фильм хочу", kind="movie", metadata_json={"status": "want"}
        )
        await repository.create(
            owner.id, title="Фильм посмотрел", kind="movie", metadata_json={"status": "watched"}
        )
        await repository.create(
            owner.id, title="Товар хочу", kind="product", metadata_json={"status": "want"}
        )
        await repository.create(
            owner.id, title="Товар купил", kind="product", metadata_json={"status": "bought"}
        )
        await repository.create(
            other.id, title="Чужой фильм", kind="movie", metadata_json={"status": "want"}
        )
        video_id = video.id

    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        videos = (await client.get("/api/v1/entries?category=video", headers=headers)).json()
        assert [item["id"] for item in videos] == [video_id]
        movies_want = (
            await client.get("/api/v1/entries?category=movie&movie_status=want", headers=headers)
        ).json()
        assert [item["title"] for item in movies_want] == ["Фильм хочу"]
        movies_watched = (
            await client.get("/api/v1/entries?movie_status=watched", headers=headers)
        ).json()
        assert [item["title"] for item in movies_watched] == ["Фильм посмотрел"]
        products = (
            await client.get(
                "/api/v1/entries?category=product&product_status=bought", headers=headers
            )
        ).json()
        assert [item["title"] for item in products] == ["Товар купил"]
        everything = (await client.get("/api/v1/entries?category=recent", headers=headers)).json()
        assert len(everything) == 5
        assert "Чужой фильм" not in [item["title"] for item in everything]
        assert (
            await client.get("/api/v1/entries?movie_status=unknown", headers=headers)
        ).status_code == 422


@pytest.mark.asyncio
async def test_fts_filters_user_and_deleted_before_limit(database, sign_init_data):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        other = await UserRepository(session).get_or_create(456)
        repository = EntryRepository(session)
        for index in range(3):
            await repository.create(other.id, title=f"молоко чужое {index}")
        deleted = await repository.create(owner.id, title="молоко удалённое")
        await repository.soft_delete(deleted.id, owner.id)
        visible = await repository.create(owner.id, title="молоко своё", kind="product")
        visible_id = visible.id

    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        response = await client.get("/api/v1/entries?category=recent&q=молоко", headers=headers)
        assert response.status_code == 200, response.text
        assert [item["id"] for item in response.json()] == [visible_id]
        filtered = await client.get("/api/v1/entries?category=product&q=молоко", headers=headers)
        assert [item["id"] for item in filtered.json()] == [visible_id]
        wrong_kind = await client.get("/api/v1/entries?category=video&q=молоко", headers=headers)
        assert wrong_kind.json() == []


@pytest.mark.asyncio
async def test_foreign_entry_is_404(database, sign_init_data):
    async with session_scope(database) as session:
        other = await UserRepository(session).get_or_create(456)
        entry = await EntryRepository(session).create(
            other.id, title="Чужая карточка", kind="movie"
        )
        entry_id = entry.id
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        assert (await client.get(f"/api/v1/entries/{entry_id}", headers=headers)).status_code == 404
        assert (
            await client.patch(f"/api/v1/entries/{entry_id}", json={"note": "x"}, headers=headers)
        ).status_code == 404
        assert (
            await client.delete(f"/api/v1/entries/{entry_id}", headers=headers)
        ).status_code == 404


@pytest.mark.asyncio
async def test_movie_enrichment_found_not_found_and_no_key(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        created = await client.post(
            "/api/v1/entries", json={"kind": "movie", "title": "Матрица"}, headers=headers
        )
        entry_id = created.json()["id"]
        assert created.json()["tmdb_status"] == "no_key"
        assert created.json()["poster_url"] is None

        app.state.tmdb_client = FakeTMDB(DETAILS)
        enriched = await client.post(f"/api/v1/entries/{entry_id}/movie/enrich", headers=headers)
        assert enriched.status_code == 200, enriched.text
        payload = enriched.json()
        assert payload["enriched"] is True and payload["status"] == "enriched"
        assert payload["entry"]["poster_url"] == DETAILS.poster_url
        assert payload["entry"]["year"] == 1999
        assert payload["entry"]["genres"] == ["Боевик", "Фантастика"]
        assert payload["entry"]["vote_average"] == 8.2

        app.state.tmdb_client = FakeTMDB(None)
        missing = await client.post(f"/api/v1/entries/{entry_id}/movie/enrich", headers=headers)
        assert missing.json()["status"] == "not_found"
        assert missing.json()["entry"]["poster_url"] == DETAILS.poster_url  # old data kept

        fresh = await client.post(
            "/api/v1/entries", json={"kind": "movie", "title": "Неизвестный"}, headers=headers
        )
        missing_entry = await client.post(
            f"/api/v1/entries/{fresh.json()['id']}/movie/enrich", headers=headers
        )
        assert missing_entry.json()["status"] == "not_found"
        assert missing_entry.json()["entry"]["poster_url"] is None
        assert missing_entry.json()["entry"]["year"] is None


@pytest.mark.asyncio
async def test_movie_enrichment_auto_runs_when_key_is_configured(database, sign_init_data):
    app = make_app(database, tmdb_api_key="tmdb-test-key")
    app.state.tmdb_client = FakeTMDB(DETAILS)
    async with client_for(app) as client:
        created = await client.post(
            "/api/v1/entries",
            json={"kind": "movie", "title": "Матрица"},
            headers=owner_headers(sign_init_data),
        )
        assert created.status_code == 201
        assert created.json()["tmdb_status"] == "enriched"
        assert created.json()["genres"] == ["Боевик", "Фантастика"]


@pytest.mark.asyncio
async def test_movie_enrichment_unavailable_keeps_entry_clean(database, sign_init_data):
    app = make_app(database, tmdb_api_key="tmdb-test-key")
    app.state.tmdb_client = FakeTMDB(error=TMDBError("TMDB request failed"))
    async with client_for(app) as client:
        response = await client.post(
            "/api/v1/entries",
            json={"kind": "movie", "title": "Матрица"},
            headers=owner_headers(sign_init_data),
        )
        assert response.status_code == 201
        assert response.json()["tmdb_status"] == "unavailable"
        assert response.json()["poster_url"] is None
    async with session_scope(database) as session:
        entry = await session.scalar(select(Entry).where(Entry.kind == "movie"))
        assert "poster_url" not in entry.metadata_json
        assert "overview" not in entry.metadata_json
        assert entry.metadata_json["tmdb_status"] == "unavailable"


@pytest.mark.asyncio
async def test_capture_entry_kind_passes_validation(database, sign_init_data):
    async with session_scope(database) as session:
        owner = await UserRepository(session).get_or_create(123)
        entry = await EntryRepository(session).create(
            owner.id, title="Заметка из capture", kind="entry", source="text"
        )
        entry_id = entry.id
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        patched = await client.patch(
            f"/api/v1/entries/{entry_id}", json={"note": "проверено"}, headers=headers
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["kind"] == "entry"
        created = await client.post(
            "/api/v1/entries",
            json={"kind": "entry", "title": "Ещё заметка"},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        assert created.json()["kind"] == "entry"


@pytest.mark.asyncio
async def test_poster_and_image_urls_allow_only_http(database, sign_init_data):
    app = make_app(database)
    headers = owner_headers(sign_init_data)
    async with client_for(app) as client:
        created = await client.post(
            "/api/v1/entries", json={"kind": "movie", "title": "Матрица"}, headers=headers
        )
        entry_id = created.json()["id"]
        for value in ("javascript:alert(1)", "data:image/png;base64,AAAA", "ftp://x/y.jpg"):
            bad = await client.patch(
                f"/api/v1/entries/{entry_id}",
                json={"poster_url": value},
                headers=headers,
            )
            assert bad.status_code == 422, value
        good = await client.patch(
            f"/api/v1/entries/{entry_id}",
            json={"poster_url": "https://image.tmdb.org/t/p/w500/p.jpg", "image_url": ""},
            headers=headers,
        )
        assert good.status_code == 200, good.text
        assert good.json()["poster_url"] == "https://image.tmdb.org/t/p/w500/p.jpg"
        assert good.json()["image_url"] == ""

        bad_product = await client.post(
            "/api/v1/entries",
            json={"kind": "product", "title": "Телефон", "image_url": "javascript:alert(1)"},
            headers=headers,
        )
        assert bad_product.status_code == 422
