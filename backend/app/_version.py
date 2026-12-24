"""Build-time version lookup; the root VERSION file is the only source."""

from importlib.metadata import version
from pathlib import Path


def _package_version() -> str:
    root_version = Path(__file__).resolve().parents[2] / "VERSION"
    if root_version.is_file():
        return root_version.read_text(encoding="utf-8").strip()
    return version("personal-ai-os-backend")


__version__ = _package_version()
