"""Base (entries) business logic: categories, filters, movies and products."""

from urllib.parse import urlsplit

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import mask_secrets
from app.db.models import Entry
from app.db.repositories import EntryRepository
from app.services.tmdb import MovieDetails, TMDBClient, TMDBError

CATEGORY_KIND: dict[str, str | None] = {
    "recent": None,
    "video": "video",
    "movie": "movie",
    "product": "product",
}
KINDS = frozenset({"note", "entry", "video", "movie", "product"})
MOVIE_STATUSES = ("want", "watched")
PRODUCT_STATUSES = ("want", "bought")

METADATA_FIELDS = frozenset(
    {
        "status",
        "rating",
        "note",
        "poster_url",
        "year",
        "genres",
        "overview",
        "vote_average",
        "tmdb_id",
        "price",
        "currency",
        "image_url",
        "description",
        "tags",
        "transcript",
        "comments",
    }
)


class EntryNotFoundError(ValueError):
    """Entry does not exist inside the owner's scope."""


class EntryValidationError(ValueError):
    """The entry payload does not match the Base rules."""


def _clean_text(value: object, name: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise EntryValidationError(f"{name} must be a string")
    value = value.strip()
    if len(value) > max_length:
        raise EntryValidationError(f"{name} is too long")
    return value


def _clean_url(value: object, name: str) -> str:
    """Allow an empty value or a plain http(s) URL; reject javascript:/data:/etc."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise EntryValidationError(f"{name} must be a string")
    value = value.strip()
    if not value:
        return ""
    if len(value) > 2048:
        raise EntryValidationError(f"{name} is too long")
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
    except ValueError as exc:
        raise EntryValidationError(f"{name} must be an http(s) URL") from exc
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not host
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise EntryValidationError(f"{name} must be an http(s) URL")
    return value


def _clean_metadata(kind: str, metadata: dict) -> dict:
    cleaned: dict = {}
    for key, value in metadata.items():
        if key not in METADATA_FIELDS:
            raise EntryValidationError(f"Unknown metadata field: {key}")
        if key == "status":
            allowed = MOVIE_STATUSES if kind == "movie" else PRODUCT_STATUSES
            if kind not in {"movie", "product"}:
                raise EntryValidationError("status is only supported for movies and products")
            if value not in allowed:
                raise EntryValidationError(f"Unknown status: {value}")
        elif key == "rating":
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10:
                raise EntryValidationError("rating must be an integer from 1 to 10")
        elif key == "year":
            if isinstance(value, bool) or not isinstance(value, int) or not 1888 <= value <= 2100:
                raise EntryValidationError("year must be a valid release year")
        elif key == "price":
            if value is None:
                pass
            elif isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
                raise EntryValidationError("price must be a non-negative number")
            else:
                value = float(value)
        elif key == "currency":
            if value is None:
                pass
            elif not isinstance(value, str) or not 1 <= len(value.strip()) <= 8:
                raise EntryValidationError("currency must be a short code")
            else:
                value = value.strip().upper()
        elif key == "genres":
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise EntryValidationError("genres must be a list of strings")
            value = [item.strip() for item in value if item.strip()][:20]
        elif key == "tags":
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise EntryValidationError("tags must be a list of strings")
            value = [item.strip().lstrip("#") for item in value if item.strip()][:20]
        elif key == "vote_average":
            if value is None:
                pass
            elif isinstance(value, bool) or not isinstance(value, int | float):
                raise EntryValidationError("vote_average must be a number")
            else:
                value = float(value)
        elif key == "tmdb_id":
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise EntryValidationError("tmdb_id must be a positive integer")
        elif key in {"poster_url", "image_url"}:
            value = _clean_url(value, key)
        elif key in {"note", "overview", "description"}:
            if value is None:
                value = ""
            elif not isinstance(value, str):
                raise EntryValidationError(f"{key} must be a string")
            else:
                value = value.strip()
        elif key == "transcript":
            if not isinstance(value, str):
                raise EntryValidationError("transcript must be a string")
        elif key == "comments" and not isinstance(value, list):
            raise EntryValidationError("comments must be a list")
        cleaned[key] = value
    return cleaned


class EntryService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repository = EntryRepository(session)

    async def list_entries(
        self,
        user_id: int,
        *,
        category: str = "recent",
        q: str | None = None,
        movie_status: str | None = None,
        product_status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Entry]:
        if category not in CATEGORY_KIND:
            raise EntryValidationError(f"Unknown category: {category}")
        if movie_status is not None and movie_status not in MOVIE_STATUSES:
            raise EntryValidationError(f"Unknown movie_status: {movie_status}")
        if product_status is not None and product_status not in PRODUCT_STATUSES:
            raise EntryValidationError(f"Unknown product_status: {product_status}")
        kind = CATEGORY_KIND[category]
        status = movie_status or product_status
        if status is not None:
            kind = "movie" if movie_status is not None else "product"
        query = (q or "").strip()
        if query:
            return await self.repository.search(
                user_id, query, limit=limit, offset=offset, kind=kind, status=status
            )
        return await self.repository.list_filtered(
            user_id, kind=kind, status=status, limit=limit, offset=offset
        )

    async def get_entry(self, entry_id: int, user_id: int) -> Entry:
        entry = await self.repository.get(entry_id, user_id)
        if entry is None:
            raise EntryNotFoundError(f"Entry {entry_id} not found")
        return entry

    async def create_entry(
        self,
        user_id: int,
        *,
        kind: str = "note",
        title: str = "",
        content: str = "",
        summary: str = "",
        url: str | None = None,
        metadata: dict | None = None,
        source: str | None = None,
    ) -> Entry:
        if kind not in KINDS:
            raise EntryValidationError(f"Unknown kind: {kind}")
        clean_metadata = _clean_metadata(kind, dict(metadata or {}))
        if kind == "movie":
            clean_metadata.setdefault("status", "want")
        if kind == "product":
            clean_metadata.setdefault("status", "want")
        entry = await self.repository.create(
            user_id,
            title=_clean_text(title, "title", 512),
            content=_clean_text(content, "content", 100_000),
            summary=_clean_text(summary, "summary", 20_000),
            source=source,
            kind=kind,
            url=_clean_text(url, "url", 2048) or None if url else None,
            metadata_json=clean_metadata,
        )
        return entry

    async def update_entry(
        self,
        entry_id: int,
        user_id: int,
        *,
        fields: dict,
        provided: set[str],
    ) -> Entry:
        entry = await self.get_entry(entry_id, user_id)
        direct = {"title", "content", "summary", "url"}
        for name in direct & provided:
            value = fields.get(name)
            if name == "url":
                entry.url = _clean_text(value, "url", 2048) or None if value else None
            else:
                setattr(entry, name, _clean_text(value, name, 100_000))
        metadata_updates = {key: fields[key] for key in METADATA_FIELDS & provided if key in fields}
        if metadata_updates:
            cleaned = _clean_metadata(entry.kind or "note", metadata_updates)
            metadata = {**(entry.metadata_json or {}), **cleaned}
            entry.metadata_json = metadata
        await self.session.flush()
        return entry

    async def delete_entry(self, entry_id: int, user_id: int) -> None:
        if not await self.repository.soft_delete(entry_id, user_id):
            raise EntryNotFoundError(f"Entry {entry_id} not found")

    async def enrich_movie(
        self, entry: Entry, client: TMDBClient | None
    ) -> tuple[str, MovieDetails | None]:
        """Attach real TMDB data; on any problem keep the entry untouched."""
        if entry.kind != "movie":
            raise EntryValidationError("Only movie entries can be enriched")
        if client is None or not client.configured:
            self._merge_metadata(entry, {"tmdb_status": "no_key"})
            return "no_key", None
        metadata = entry.metadata_json or {}
        year = metadata.get("year") if isinstance(metadata.get("year"), int) else None
        try:
            details = await client.search_movie(entry.title, year)
        except TMDBError as exc:
            self._merge_metadata(entry, {"tmdb_status": "unavailable"})
            last_error = mask_secrets(str(exc))
            self._merge_metadata(entry, {"tmdb_error": last_error})
            return "unavailable", None
        if details is None:
            self._merge_metadata(entry, {"tmdb_status": "not_found"})
            return "not_found", None
        self._merge_metadata(
            entry,
            {
                "tmdb_status": "enriched",
                "tmdb_id": details.tmdb_id,
                "poster_url": details.poster_url,
                "overview": details.overview,
                "vote_average": details.vote_average,
                "genres": list(details.genres),
                **({"year": details.year} if details.year else {}),
            },
        )
        return "enriched", details

    def _merge_metadata(self, entry: Entry, values: dict) -> None:
        entry.metadata_json = {**(entry.metadata_json or {}), **values}


def entry_payload(entry: Entry) -> dict:
    """Flatten the Base card fields used by the API response model."""
    metadata = entry.metadata_json or {}
    return {
        "id": entry.id,
        "kind": entry.kind,
        "source": entry.source,
        "title": entry.title,
        "content": entry.content,
        "summary": entry.summary,
        "url": entry.url,
        "created_at": entry.created_at,
        "updated_at": entry.updated_at,
        "status": metadata.get("status"),
        "rating": metadata.get("rating"),
        "note": metadata.get("note"),
        "poster_url": metadata.get("poster_url"),
        "year": metadata.get("year"),
        "genres": metadata.get("genres") or [],
        "overview": metadata.get("overview"),
        "vote_average": metadata.get("vote_average"),
        "price": metadata.get("price"),
        "currency": metadata.get("currency"),
        "image_url": metadata.get("image_url"),
        "description": metadata.get("description"),
        "tags": metadata.get("tags") or [],
        "tmdb_status": metadata.get("tmdb_status"),
        "offers_checked_at": metadata.get("offers_checked_at"),
        "metadata": metadata,
    }
