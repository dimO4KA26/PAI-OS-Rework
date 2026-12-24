"""Entry repository with user-scoped FTS search and Base filters."""

import re

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utc_now
from app.db.models import Entry

_SAFE_LIMIT = 100


def fts_query(query: str) -> str:
    tokens = re.findall(r"\w+", query, flags=re.UNICODE)
    return " ".join(f'"{token}"' for token in tokens)


def _status_expression(column: str = "entries.metadata_json") -> str:
    return f"json_extract({column}, '$.status')"


class EntryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        user_id: int,
        *,
        title: str = "",
        content: str = "",
        summary: str = "",
        source: str | None = None,
        kind: str | None = None,
        url: str | None = None,
        capture_id: int | None = None,
        metadata_json: dict | None = None,
    ) -> Entry:
        entry = Entry(
            user_id=user_id,
            title=title,
            content=content,
            summary=summary,
            source=source,
            kind=kind,
            url=url,
            capture_id=capture_id,
            metadata_json=metadata_json or {},
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def get(self, entry_id: int, user_id: int) -> Entry | None:
        return await self.session.scalar(
            select(Entry).where(
                Entry.id == entry_id,
                Entry.user_id == user_id,
                Entry.deleted_at.is_(None),
            )
        )

    def _filtered_statement(
        self,
        user_id: int,
        *,
        kind: str | None = None,
        status: str | None = None,
    ):
        statement = select(Entry).where(Entry.user_id == user_id, Entry.deleted_at.is_(None))
        if kind is not None:
            statement = statement.where(Entry.kind == kind)
        if status is not None:
            statement = statement.where(
                text(f"{_status_expression()} = :entry_status")
            ).params(entry_status=status)
        return statement

    async def list_recent(self, user_id: int, limit: int = 20, offset: int = 0) -> list[Entry]:
        result = await self.session.scalars(
            select(Entry)
            .where(Entry.user_id == user_id, Entry.deleted_at.is_(None))
            .order_by(Entry.created_at.desc(), Entry.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.all())

    async def list_filtered(
        self,
        user_id: int,
        *,
        kind: str | None = None,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Entry]:
        statement = (
            self._filtered_statement(user_id, kind=kind, status=status)
            .order_by(Entry.created_at.desc(), Entry.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.scalars(statement)
        return list(result.all())

    async def search(
        self,
        user_id: int,
        query: str,
        limit: int = 20,
        offset: int = 0,
        *,
        kind: str | None = None,
        status: str | None = None,
    ) -> list[Entry]:
        normalized = fts_query(query)
        if not normalized:
            return await self.list_filtered(
                user_id, kind=kind, status=status, limit=limit, offset=offset
            )
        conditions = [
            "entries_fts MATCH :query",
            "entries.user_id = :user_id",
            "entries.deleted_at IS NULL",
        ]
        params: dict = {
            "query": normalized,
            "user_id": user_id,
            "limit": max(1, min(limit, _SAFE_LIMIT)),
            "offset": max(0, offset),
        }
        if kind is not None:
            conditions.append("entries.kind = :kind")
            params["kind"] = kind
        if status is not None:
            conditions.append(f"{_status_expression()} = :status")
            params["status"] = status
        statement = select(Entry).from_statement(
            text(
                f"""
                SELECT entries.*
                FROM entries_fts
                JOIN entries ON entries.id = entries_fts.rowid
                WHERE {" AND ".join(conditions)}
                ORDER BY bm25(entries_fts), entries.created_at DESC, entries.id DESC
                LIMIT :limit OFFSET :offset
                """
            )
        )
        result = await self.session.scalars(statement, params)
        return list(result.all())

    async def soft_delete(self, entry_id: int, user_id: int) -> bool:
        entry = await self.get(entry_id, user_id)
        if entry is None:
            return False
        entry.deleted_at = utc_now()
        await self.session.flush()
        return True

    async def update(self, entry: Entry, **fields: object) -> Entry:
        for name, value in fields.items():
            setattr(entry, name, value)
        await self.session.flush()
        return entry
