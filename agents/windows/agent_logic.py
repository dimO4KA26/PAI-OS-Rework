"""Pure logic for the Windows 11 Screen Time agent.

Everything here is standard-library only and platform independent, so the
aggregation, idle handling and offline queue can be covered by pytest on
Linux. The actual Windows collection lives in ``screen_time_agent.py``.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from datetime import date, datetime
from pathlib import Path

DEFAULT_IDLE_THRESHOLD_SECONDS = 90
DEFAULT_QUEUE_MAX_ITEMS = 200


# ---------------------------------------------------------------------------
# .env
# ---------------------------------------------------------------------------
def load_env(path: str | Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file (comments, quotes, ``export``)."""
    env_path = Path(path)
    if not env_path.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def read_config(env_path: str | Path) -> dict[str, str]:
    """Config = process environment overlaid with the local .env file."""
    config = dict(os.environ)
    config.update(load_env(env_path))
    return config


# ---------------------------------------------------------------------------
# Idle handling and aggregation
# ---------------------------------------------------------------------------
def screen_seconds(
    elapsed_seconds: int,
    idle_seconds: int,
    idle_threshold_seconds: int = DEFAULT_IDLE_THRESHOLD_SECONDS,
) -> int:
    """Seconds of an interval that count as real screen time.

    Idle time at or above the threshold means the whole interval was away
    from the PC and counts as nothing; smaller idle gaps are subtracted.
    """
    if elapsed_seconds <= 0:
        return 0
    if idle_seconds >= idle_threshold_seconds:
        return 0
    return max(0, elapsed_seconds - max(0, idle_seconds))


def record_sample(apps: dict[str, int], app_name: str | None, seconds: int) -> None:
    """Attribute ``seconds`` to one app in the running daily accumulator."""
    if seconds <= 0:
        return
    name = (app_name or "").strip() or "Unknown"
    apps[name] = apps.get(name, 0) + int(seconds)


def new_state(day: date) -> dict:
    return {"date": day.isoformat(), "apps": {}}


def roll_day(state: dict | None, day: date) -> dict:
    """Keep today's accumulator, or start a fresh one after midnight."""
    if not state or state.get("date") != day.isoformat():
        return new_state(day)
    return state


def load_state(path: str | Path) -> dict | None:
    state_path = Path(path)
    if not state_path.exists():
        return None
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("apps"), dict):
        return None
    return data


def save_state(path: str | Path, state: dict) -> None:
    _atomic_write_json(Path(path), state)


def build_payload(
    apps: dict[str, int], *, collected_at: datetime, local_date: date
) -> dict:
    """Same clean JSON format the iPhone Shortcut sends."""
    durations = {
        name.strip(): int(seconds)
        for name, seconds in apps.items()
        if name.strip() and int(seconds) > 0
    }
    ordered = sorted(durations.items(), key=lambda item: (-item[1], item[0]))
    return {
        "collected_at": collected_at.isoformat(),
        "date": local_date.isoformat(),
        "total_screen_time_seconds": sum(durations.values()),
        "apps": [
            {"name": name, "duration_seconds": seconds} for name, seconds in ordered
        ],
    }


# ---------------------------------------------------------------------------
# Offline queue
# ---------------------------------------------------------------------------
def _atomic_write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


class OfflineQueue:
    """JSON file queue of reports waiting for a successful upload."""

    def __init__(self, path: str | Path, *, max_items: int = DEFAULT_QUEUE_MAX_ITEMS):
        self.path = Path(path)
        self.max_items = max(1, max_items)

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        return [item for item in items if isinstance(item, dict)]

    def append(self, payload: dict) -> int:
        """Append one report; the queue never grows past ``max_items``."""
        items = self.load()
        items.append(payload)
        if len(items) > self.max_items:
            items = items[-self.max_items :]
        _atomic_write_json(self.path, {"version": 1, "items": items})
        return len(items)

    def replace(self, items: list[dict]) -> None:
        """Rewrite the queue (used after retrying the pending reports)."""
        _atomic_write_json(self.path, {"version": 1, "items": list(items)})

    def clear(self) -> None:
        self.replace([])

    def __len__(self) -> int:
        return len(self.load())
