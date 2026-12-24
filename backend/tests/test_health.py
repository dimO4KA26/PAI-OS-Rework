"""Health endpoint metadata."""

import re
import subprocess

import httpx
import pytest

from app.core.config import PROJECT_ROOT, Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_health_returns_version_and_commit_sha(database):
    app = create_app(Settings(), database)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    version = (PROJECT_ROOT / "VERSION").read_text().strip()
    sha = subprocess.check_output(
        ["git", "-C", str(PROJECT_ROOT), "rev-parse", "--short=7", "HEAD"], text=True
    ).strip()
    assert data["status"] == "ok"
    assert data["version"] == data["app_version"] == data["APP_VERSION"] == version
    assert data["sha"] == data["SHA"] == sha
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["date"])
    assert data["build_date"] == data["date"]
