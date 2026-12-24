"""TMDB client: real payloads only, honest fallbacks without a key."""

import httpx
import pytest

from app.services.tmdb import TMDBClient, TMDBError

SEARCH_PAYLOAD = {
    "results": [
        {
            "id": 603,
            "title": "Матрица",
            "original_title": "The Matrix",
            "release_date": "1999-03-30",
            "overview": "Хакер узнаёт правду.",
            "poster_path": "/poster.jpg",
            "vote_average": 8.2,
            "vote_count": 25000,
            "genre_ids": [28, 878],
        }
    ]
}
DETAIL_PAYLOAD = {
    "id": 603,
    "title": "Матрица",
    "original_title": "The Matrix",
    "release_date": "1999-03-30",
    "overview": "Хакер узнаёт правду о мире.",
    "poster_path": "/poster.jpg",
    "genres": [{"id": 28, "name": "Боевик"}, {"id": 878, "name": "Фантастика"}],
    "vote_average": 8.2,
    "vote_count": 25000,
}


def tmdb_client(handler, api_key="test-key"):
    calls = []

    def recording(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(recording))
    return TMDBClient(api_key, http), calls, http


def handler_for(search=SEARCH_PAYLOAD, detail=DETAIL_PAYLOAD, detail_status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/search/movie"):
            assert request.url.params["api_key"] == "test-key"
            return httpx.Response(200, json=search)
        if "/movie/" in request.url.path:
            return httpx.Response(detail_status, json=detail)
        return httpx.Response(404, json={})

    return handler


@pytest.mark.asyncio
async def test_search_movie_returns_real_details():
    client, calls, http = tmdb_client(handler_for())
    try:
        details = await client.search_movie("Матрица")
    finally:
        await http.aclose()
    assert details is not None
    assert details.tmdb_id == 603
    assert details.title == "Матрица"
    assert details.year == 1999
    assert details.poster_url == "https://image.tmdb.org/t/p/w500/poster.jpg"
    assert details.genres == ("Боевик", "Фантастика")
    assert details.vote_average == 8.2
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_missing_movie_returns_none():
    client, _calls, http = tmdb_client(handler_for(search={"results": []}))
    try:
        assert await client.search_movie("Нет такого фильма") is None
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_without_key_no_request_and_no_fake_data():
    client, calls, http = tmdb_client(handler_for(), api_key=None)
    try:
        assert client.configured is False
        assert await client.search_movie("Матрица") is None
    finally:
        await http.aclose()
    assert calls == []


@pytest.mark.asyncio
async def test_detail_failure_does_not_invent_genres():
    client, _calls, http = tmdb_client(handler_for(detail_status=500))
    try:
        details = await client.search_movie("Матрица")
    finally:
        await http.aclose()
    assert details is not None
    assert details.genres == ()
    assert details.year == 1999


@pytest.mark.asyncio
async def test_rejected_key_raises_tmdb_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"status_message": "Invalid API key"})

    client, _calls, http = tmdb_client(handler)
    try:
        with pytest.raises(TMDBError):
            await client.search_movie("Матрица")
    finally:
        await http.aclose()
