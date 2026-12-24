"""SQLAlchemy base and UTC-aware datetime type."""

from datetime import datetime

from sqlalchemy import DateTime, event, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.core.time import to_utc, utc_now
from app.db.fts import install_fts, remove_fts


class UTCDateTime(TypeDecorator[datetime]):
    """Store UTC and restore timezone-aware values from SQLite."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def load_dialect_impl(self, dialect: object):
        if dialect.name == "sqlite":
            from sqlalchemy.dialects.sqlite import DATETIME

            return DATETIME(
                timezone=True,
                storage_format=(
                    "%(year)04d-%(month)02d-%(day)02d "
                    "%(hour)02d:%(minute)02d:%(second)02d.%(microsecond)06d+00:00"
                ),
            )
        return dialect.type_descriptor(self.impl)

    def process_bind_param(self, value: datetime | None, dialect: object) -> datetime | None:
        return to_utc(value) if value is not None else None

    def process_result_value(
        self, value: datetime | str | None, dialect: object
    ) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return to_utc(value)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, server_default=func.current_timestamp(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.current_timestamp(),
        nullable=False,
    )


@event.listens_for(Base.metadata, "after_create")
def _install_fts(metadata: object, connection: object, **kwargs: object) -> None:
    if connection.dialect.name == "sqlite":
        install_fts(connection)


@event.listens_for(Base.metadata, "before_drop")
def _remove_fts(metadata: object, connection: object, **kwargs: object) -> None:
    if connection.dialect.name == "sqlite":
        remove_fts(connection)
