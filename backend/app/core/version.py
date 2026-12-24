"""Version metadata sourced only from VERSION and Git."""

import asyncio
import re
import subprocess
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.core.config import PROJECT_ROOT
from app.core.time import UTC


@dataclass(frozen=True)
class BuildInfo:
    version: str
    sha: str
    date: str | None


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def read_build_info(root: Path = PROJECT_ROOT) -> BuildInfo:
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("VERSION must contain a semantic version")
    sha = _git(root, "rev-parse", "--short=7", "HEAD") or "unknown"
    commit_date = _git(root, "show", "-s", "--format=%cI", "HEAD")
    date = None
    if commit_date:
        with suppress(ValueError):
            date = datetime.fromisoformat(commit_date).astimezone(UTC).date().isoformat()
    return BuildInfo(version=version, sha=sha, date=date)


async def get_build_info(root: Path = PROJECT_ROOT) -> BuildInfo:
    return await asyncio.to_thread(read_build_info, root)
