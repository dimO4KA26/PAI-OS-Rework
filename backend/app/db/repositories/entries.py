"""Entry repository with user-scoped FTS search."""

import re

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.time import utc_now
from app.db.models import Entry


def fts_query(query: str) -> str:
    tokens = re.findall(r"\w+", query, flags=re.UNICODE)
    return " ".join(f'"{token}"' for token in tokens)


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

    async def list_recent(self, user_id: int, limit: int = 20, offset: int = 0) -> list[Entry]:
        result = await self.session.scalars(
            select(Entry)
            .where(Entry.user_id == user_id, Entry.deleted_at.is_(None))
            .order_by(Entry.created_at.desc(), Entry.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.all())

    async def search(
        self, user_id: int, query: str, limit: int = 20, offset: int = 0
    ) -> list[Entry]:
        normalized = fts_query(query)
        if not normalized:
            return await self.list_recent(user_id, limit=limit, offset=offset)
        statement = select(Entry).from_statement(
            text(
                """
                SELECT entries.*
                FROM entries_fts
                JOIN entries ON entries.id = entries_fts.rowid
                WHERE entries_fts MATCH :query
                  AND entries.user_id = :user_id
                  AND entries.deleted_at IS NULL
                ORDER BY bm25(entries_fts), entries.created_at DESC, entries.id DESC
                LIMIT :limit OFFSET :offset
                """
            )
        )
        result = await self.session.scalars(
            statement, {"query": normalized, "user_id": user_id, "limit": limit, "offset": offset}
        )
        return list(result.all())

    async def soft_delete(self, entry_id: int, user_id: int) -> bool:
        entry = await self.get(entry_id, user_id)
        if entry is None:
            return False
        entry.deleted_at = utc_now()
        await self.session.flush()
        return True
