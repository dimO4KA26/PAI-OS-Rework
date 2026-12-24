"""Validation for local capture files under the project data directories."""

import asyncio
import os
from pathlib import Path

from app.core.config import PROJECT_ROOT, get_settings

UPLOAD_SUBDIR = Path("data") / "uploads"
DEFAULT_VIDEO_TEMP_SUBDIR = Path("data") / "tmp" / "video"


class CapturePathError(ValueError):
    """Raised when a capture path is outside the permitted data directories."""


def _project_root() -> Path:
    # Resolve lazily so tests can point PROJECT_ROOT at a temporary directory.
    return Path(PROJECT_ROOT).resolve()


def video_temp_root() -> Path:
    """Return VIDEO_TEMP_DIR from settings, resolved inside the project when relative."""
    configured = getattr(get_settings(), "video_temp_dir", None) or str(DEFAULT_VIDEO_TEMP_SUBDIR)
    root = Path(configured)
    if not root.is_absolute():
        root = _project_root() / root
    return Path(os.path.abspath(root))


def uploads_root() -> Path:
    return _project_root() / UPLOAD_SUBDIR


def capture_roots() -> tuple[Path, Path]:
    return video_temp_root(), uploads_root()


def ensure_capture_root(path: str | Path) -> Path:
    """Create a permitted root directory and return its absolute path."""
    root = Path(os.path.abspath(Path(path)))
    if root not in capture_roots():
        raise CapturePathError("Path is outside allowed directories")
    root.mkdir(parents=True, exist_ok=True)
    return root


def validate_capture_path(path: str | Path) -> Path:
    if not isinstance(path, (str, Path)) or not str(path).strip():
        raise CapturePathError("Local capture path is required")
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = _project_root() / candidate
    try:
        lexical = Path(os.path.abspath(candidate))
        resolved = candidate.resolve()
        for root in capture_roots():
            if lexical == root or not lexical.is_relative_to(root):
                continue
            if root.resolve() == root and resolved != root and resolved.is_relative_to(root):
                return resolved
    except (OSError, RuntimeError) as exc:
        raise CapturePathError("Local capture path could not be resolved") from exc
    raise CapturePathError("Local capture path is outside allowed directories")


async def async_validate_capture_path(path: str | Path) -> Path:
    return await asyncio.to_thread(validate_capture_path, path)


async def async_ensure_capture_root(path: str | Path) -> Path:
    return await asyncio.to_thread(ensure_capture_root, path)
