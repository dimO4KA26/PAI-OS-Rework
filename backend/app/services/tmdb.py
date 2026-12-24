"""TMDB movie lookup with an honest fallback when no key is configured."""

import logging
from dataclasses import dataclass, field

import httpx

from app.core.logging import mask_secrets

logger = logging.getLogger(__name__)

TMDB_BASE_URL = "https://api.themoviedb.org/3"
TMDB_POSTER_BASE = "https://image.tmdb.org/t/p/w500"


class TMDBError(RuntimeError):
    """TMDB is configured but the request failed (network, HTTP, bad payload)."""


@dataclass(frozen=True)
class MovieDetails:
    tmdb_id: int
    title: str
    year: int | None = None
    overview: str = ""
    poster_url: str | None = None
    genres: tuple[str, ...] = field(default_factory=tuple)
    vote_average: float | None = None
    vote_count: int | None = None
    original_title: str | None = None
    release_date: str | None = None


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _float_or_none(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _poster_url(path: object) -> str | None:
    value = _text(path)
    if not value.startswith("/"):
        return None
    return f"{TMDB_POSTER_BASE}{value}"


def parse_movie(result: dict, detail: dict | None = None) -> MovieDetails | None:
    """Build details from real TMDB payloads only; never guess missing fields."""
    detail = detail or {}
    tmdb_id = _int_or_none(detail.get("id")) or _int_or_none(result.get("id"))
    if not tmdb_id:
        return None
    release_date = _text(detail.get("release_date")) or _text(result.get("release_date"))
    year = int(release_date[:4]) if release_date[:4].isdigit() else None
    genres: list[str] = []
    for genre in detail.get("genres") or []:
        if isinstance(genre, dict) and _text(genre.get("name")):
            genres.append(_text(genre.get("name")))
    return MovieDetails(
        tmdb_id=tmdb_id,
        title=_text(detail.get("title")) or _text(result.get("title")) or _text(result.get("name")),
        original_title=_text(detail.get("original_title"))
        or _text(result.get("original_title"))
        or None,
        year=year,
        overview=_text(detail.get("overview")) or _text(result.get("overview")),
        poster_url=_poster_url(detail.get("poster_path")) or _poster_url(result.get("poster_path")),
        genres=tuple(dict.fromkeys(genres)),
        vote_average=_float_or_none(detail.get("vote_average"))
        if detail.get("vote_average") is not None
        else _float_or_none(result.get("vote_average")),
        vote_count=_int_or_none(detail.get("vote_count"))
        if detail.get("vote_count") is not None
        else _int_or_none(result.get("vote_count")),
        release_date=release_date or None,
    )


class TMDBClient:
    """Small async TMDB v3 client. Without a key every lookup returns ``None``."""

    def __init__(
        self,
        api_key: str | None,
        client: httpx.AsyncClient | None = None,
        *,
        base_url: str = TMDB_BASE_URL,
        timeout: float = 10,
    ) -> None:
        self.api_key = (api_key or "").strip() or None
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.client = client
        self._owns_client = False

    @property
    def configured(self) -> bool:
        return self.api_key is not None

    def _http(self) -> httpx.AsyncClient:
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=self.timeout)
            self._owns_client = True
        return self.client

    async def _get(self, path: str, params: dict | None = None) -> dict:
        if not self.api_key:
            raise TMDBError("TMDB API key is not configured")
        try:
            response = await self._http().get(
                f"{self.base_url}{path}",
                params={**(params or {}), "api_key": self.api_key},
            )
        except httpx.HTTPError as exc:
            raise TMDBError("TMDB request failed") from exc
        if response.status_code == 401 or response.status_code == 403:
            raise TMDBError("TMDB rejected the API key")
        if response.status_code >= 400:
            raise TMDBError(f"TMDB returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise TMDBError("TMDB returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise TMDBError("TMDB returned an invalid payload")
        return data

    async def search_movie(self, query: str, year: int | None = None) -> MovieDetails | None:
        title = (query or "").strip()
        if not self.configured or not title:
            return None
        params: dict = {"query": title, "language": "ru-RU", "include_adult": "false"}
        if year:
            params["year"] = str(year)
        data = await self._get("/search/movie", params)
        results = data.get("results") or []
        if not isinstance(results, list):
            return None
        result = next(
            (item for item in results if isinstance(item, dict) and _int_or_none(item.get("id"))),
            None,
        )
        if result is None:
            return None
        movie_id = _int_or_none(result.get("id"))
        try:
            detail = await self._get(f"/movie/{movie_id}", {"language": "ru-RU"})
        except TMDBError as exc:
            # Genres stay empty: TMDB genre ids must not be converted into invented names.
            logger.warning("TMDB detail lookup failed: %s", mask_secrets(str(exc)))
            detail = None
        return parse_movie(result, detail)

    async def aclose(self) -> None:
        if self._owns_client:
            await self.client.aclose()
