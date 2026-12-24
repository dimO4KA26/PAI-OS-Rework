"""Shared async database and Telegram fixtures."""

import hashlib
import hmac
import json
from datetime import datetime
from urllib.parse import urlencode

import pytest
import pytest_asyncio

from app.core import paths
from app.core.time import UTC, utc_now
from app.db import Base, create_engine, create_session_factory


@pytest_asyncio.fixture
async def database(tmp_path):
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = create_session_factory(engine)
    yield factory
    await engine.dispose()


@pytest.fixture
def sign_init_data():
    def sign(
        bot_token: str,
        user_id: int,
        *,
        auth_date: datetime | None = None,
        username: str = "owner",
    ) -> str:
        values = {
            "auth_date": str(int((auth_date or utc_now()).timestamp())),
            "query_id": "test-query",
            "user": json.dumps(
                {"id": user_id, "username": username, "first_name": "Owner"},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        }
        data_check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
        secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        values["hash"] = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        return urlencode(values)

    return sign


@pytest.fixture
def capture_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PROJECT_ROOT", tmp_path)
    video = tmp_path / "data" / "tmp" / "video"
    uploads = tmp_path / "data" / "uploads"
    video.mkdir(parents=True)
    uploads.mkdir(parents=True)
    return video, uploads


@pytest.fixture
def fixed_now() -> datetime:
    return datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
