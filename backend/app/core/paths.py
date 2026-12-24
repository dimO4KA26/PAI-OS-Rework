"""Validation for local capture files under the project data directories."""

import asyncio
import os
from pathlib import Path

from app.core.config import PROJECT_ROOT


class CapturePathError(ValueError):
    """Raised when a capture path is outside the permitted data directories."""


def capture_roots() -> tuple[Path, Path]:
    root = PROJECT_ROOT.resolve()
    return root / "data" / "tmp" / "video", root / "data" / "uploads"


def validate_capture_path(path: str | Path) -> Path:
    if not isinstance(path, (str, Path)) or not str(path).strip():
        raise CapturePathError("Local capture path is required")
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT.resolve() / candidate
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
