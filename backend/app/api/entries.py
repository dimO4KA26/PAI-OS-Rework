"""Owner-only Base API: entries, TMDB movies and Moldova product offers."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai import AIRouter
from app.api.deps import Principal, get_app_settings, get_session, require_owner_tg
from app.api.today import get_ai_router
from app.core.config import Settings
from app.db.models import Entry
from app.services.entries import (
    METADATA_FIELDS,
    EntryNotFoundError,
    EntryService,
    EntryValidationError,
    entry_payload,
)
from app.services.products import ProductOfferService
from app.services.tmdb import TMDBClient, TMDBError

router = APIRouter(prefix="/api/v1/entries", tags=["entries"])

Category = Literal["recent", "video", "movie", "product"]
MovieStatus = Literal["want", "watched"]
ProductStatus = Literal["want", "bought"]
EntryKind = Literal["note", "entry", "video", "movie", "product"]


class EntryOut(BaseModel):
    id: int
    kind: str | None = None
    source: str | None = None
    title: str
    content: str
    summary: str
    url: str | None = None
    status: str | None = None
    rating: int | None = None
    note: str | None = None
    poster_url: str | None = None
    year: int | None = None
    genres: list[str] = Field(default_factory=list)
    overview: str | None = None
    vote_average: float | None = None
    price: float | None = None
    currency: str | None = None
    image_url: str | None = None
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    tmdb_status: str | None = None
    offers_checked_at: str | None = None
    metadata: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class CardFields(BaseModel):
    title: str | None = Field(default=None, max_length=512)
    content: str | None = None
    summary: str | None = None
    url: str | None = Field(default=None, max_length=2048)
    status: str | None = None
    rating: int | None = None
    note: str | None = None
    poster_url: str | None = None
    year: int | None = None
    genres: list[str] | None = None
    overview: str | None = None
    vote_average: float | None = None
    price: float | None = None
    currency: str | None = None
    image_url: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class EntryCreate(CardFields):
    kind: EntryKind = "note"
    title: str = Field(min_length=1, max_length=512)


class EntryUpdate(CardFields):
    pass


class MovieEnrichOut(BaseModel):
    entry: EntryOut
    enriched: bool
    status: Literal["enriched", "not_found", "no_key", "unavailable"]
    details: dict | None = None


class OfferOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    entry_id: int
    price: float | None
    currency: str | None
    source_name: str | None
    url: str
    checked_at: datetime | None
    verified: bool


class OfferSearchOut(BaseModel):
    entry_id: int
    query: str
    ai_used: bool
    checked_at: datetime
    offers: list[OfferOut]


def _out(entry: Entry) -> dict:
    return entry_payload(entry)


def _metadata_from(fields: dict) -> dict:
    return {key: value for key, value in fields.items() if key in METADATA_FIELDS}


async def get_tmdb_client(request: Request, settings: Settings = Depends(get_app_settings)):
    """Return the app TMDB client or build a temporary one; tests may inject a fake."""
    client = getattr(request.app.state, "tmdb_client", None)
    if client is not None:
        yield client
        return
    client = TMDBClient(settings.tmdb_api_key)
    try:
        yield client
    finally:
        await client.aclose()


def _service(session: AsyncSession) -> EntryService:
    return EntryService(session)


@router.get("", response_model=list[EntryOut])
@router.get("/", response_model=list[EntryOut], include_in_schema=False)
async def list_entries(
    category: Category = "recent",
    q: str | None = Query(default=None, max_length=512),
    movie_status: MovieStatus | None = None,
    product_status: ProductStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    try:
        entries = await _service(session).list_entries(
            principal.user_id,
            category=category,
            q=q,
            movie_status=movie_status,
            product_status=product_status,
            limit=limit,
            offset=offset,
        )
    except EntryValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return [_out(entry) for entry in entries]


@router.post("", response_model=EntryOut, status_code=status.HTTP_201_CREATED)
@router.post(
    "/", response_model=EntryOut, status_code=status.HTTP_201_CREATED, include_in_schema=False
)
async def create_entry(
    payload: EntryCreate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    tmdb: Any = Depends(get_tmdb_client),
) -> dict:
    provided = {name: getattr(payload, name) for name in payload.model_fields_set}
    try:
        entry = await _service(session).create_entry(
            principal.user_id,
            kind=payload.kind,
            title=payload.title,
            content=payload.content or "",
            summary=payload.summary or "",
            url=payload.url,
            metadata=_metadata_from(provided),
            source="base",
        )
        if payload.kind == "movie":
            await _service(session).enrich_movie(entry, tmdb)
    except EntryValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _out(entry)


@router.get("/{entry_id}", response_model=EntryOut)
async def get_entry(
    entry_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> dict:
    try:
        entry = await _service(session).get_entry(entry_id, principal.user_id)
    except EntryNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entry not found") from exc
    return _out(entry)


@router.patch("/{entry_id}", response_model=EntryOut)
async def update_entry(
    entry_id: int,
    payload: EntryUpdate,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> dict:
    provided = payload.model_fields_set
    fields = {name: getattr(payload, name) for name in provided}
    try:
        entry = await _service(session).update_entry(
            entry_id,
            principal.user_id,
            fields=fields,
            provided=set(provided),
        )
    except EntryNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entry not found") from exc
    except EntryValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _out(entry)


@router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_entry(
    entry_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
) -> None:
    try:
        await _service(session).delete_entry(entry_id, principal.user_id)
    except EntryNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entry not found") from exc
    return None


@router.post("/{entry_id}/movie/enrich", response_model=MovieEnrichOut)
async def enrich_movie(
    entry_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    tmdb: Any = Depends(get_tmdb_client),
) -> dict:
    service = _service(session)
    try:
        entry = await service.get_entry(entry_id, principal.user_id)
        result, details = await service.enrich_movie(entry, tmdb)
    except EntryNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entry not found") from exc
    except EntryValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except TMDBError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "TMDB is unavailable") from exc
    return {
        "entry": _out(entry),
        "enriched": result == "enriched",
        "status": result,
        "details": {
            "tmdb_id": details.tmdb_id,
            "title": details.title,
            "year": details.year,
            "genres": list(details.genres),
        }
        if details
        else None,
    }


@router.get("/{entry_id}/offers", response_model=list[OfferOut])
async def list_offers(
    entry_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await ProductOfferService(session).list_offers(entry_id, principal.user_id)
    except EntryNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entry not found") from exc


@router.post("/{entry_id}/offers/search", response_model=OfferSearchOut)
async def search_offers(
    entry_id: int,
    principal: Principal = Depends(require_owner_tg),
    session: AsyncSession = Depends(get_session),
    ai_router: AIRouter = Depends(get_ai_router),
):
    service = ProductOfferService(session, ai_router)
    try:
        result = await service.search_offers(entry_id, principal.user_id)
    except EntryNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Entry not found") from exc
    except EntryValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    offers = await service.list_offers(entry_id, principal.user_id)
    return {
        "entry_id": entry_id,
        "query": result.query,
        "ai_used": result.ai_used,
        "checked_at": result.checked_at,
        "offers": offers,
    }
