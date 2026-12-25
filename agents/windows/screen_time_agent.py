#!/usr/bin/env python3
"""Windows 11 Screen Time agent: one script, one JSON format, one token.

Reads settings from a local ``.env`` file next to the script (no baked-in
addresses or keys), samples the foreground app with plain ctypes
(user32.dll / kernel32.dll — no PowerShell launches), respects idle time
(unsigned 32-bit tick math, safe for uptime over 49 days), clamps the
wall time of one sample so a laptop sleep never dumps hours into an app,
keeps a daily accumulator, and POSTs the same clean JSON the iPhone
Shortcut sends to ``POST /api/v1/screen-time/reports`` with
``Authorization: Bearer <DEVICE_TOKEN>``.

Sampling and syncing are separate: ``SAMPLE_INTERVAL_SECONDS`` (default
30) controls accumulation, ``SYNC_INTERVAL_SECONDS`` (default 300)
controls how often reports hit the server. If the server is unreachable
the report goes into a local JSON offline queue and is retried on the
next sync.

Usage:
    python screen_time_agent.py            # run forever (Task Scheduler / manual)
    python screen_time_agent.py --once     # one collection + sync, then exit
    python screen_time_agent.py --dry-run  # print the payload, no network
"""

from __future__ import annotations

import argparse
import ctypes
import json
import sys
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from agent_logic import (
    DEFAULT_IDLE_THRESHOLD_SECONDS,
    OfflineQueue,
    build_payload,
    load_state,
    read_config,
    record_sample,
    roll_day,
    save_state,
    screen_seconds,
)

SCRIPT_DIR = Path(__file__).resolve().parent
REPORTS_PATH = "/api/v1/screen-time/reports"
DEFAULT_SAMPLE_INTERVAL_SECONDS = 30
DEFAULT_SYNC_INTERVAL_SECONDS = 300
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
# Plain HTTP is accepted only for loopback debugging and only when the
# operator explicitly opts in with ALLOW_INSECURE_HTTP=1 in .env.
ALLOW_INSECURE_HTTP_ENV = "ALLOW_INSECURE_HTTP"
_TRUTHY_ENV_VALUES = frozenset({"1", "true", "yes", "on"})
_LOCAL_HTTP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class _LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


# ---------------------------------------------------------------------------
# Pure helpers (covered by pytest on Linux).
# ---------------------------------------------------------------------------
def unsigned_idle_seconds(tick_count_ms: int, last_input_ms: int) -> int:
    """Idle seconds from two 32-bit tick values.

    The tick counter wraps every ~49.7 days, so the difference must be
    computed as an unsigned 32-bit subtraction: correct for uptime well
    beyond 24.8 days (and for signed readings of ``GetTickCount``).
    """
    return ((int(tick_count_ms) - int(last_input_ms)) & 0xFFFFFFFF) // 1000


def clamp_elapsed(elapsed_seconds: int, sample_interval_seconds: int) -> int:
    """Cap one sample's wall time so sleep/pause never counts as screen time.

    A healthy gap between samples is about one interval; anything beyond
    two intervals is treated as a sleep or pause and clamped down.
    """
    return max(0, min(int(elapsed_seconds), max(0, int(sample_interval_seconds)) * 2))


def elapsed_since(previous_iso: str | None, moment: datetime, *, fallback: int) -> int:
    """Seconds since the previous sample stamp; missing/bad stamps use fallback."""
    if not previous_iso:
        return max(0, fallback)
    try:
        previous = datetime.fromisoformat(previous_iso)
    except ValueError:
        return max(0, fallback)
    if previous.tzinfo is None and moment.tzinfo is not None:
        previous = previous.replace(tzinfo=moment.tzinfo)
    return max(0, int((moment - previous).total_seconds()))


# ---------------------------------------------------------------------------
# API base URL policy: HTTPS everywhere, loopback HTTP only on explicit opt-in.
# ---------------------------------------------------------------------------
def env_allows_insecure_http(config: dict) -> bool:
    """True only when ALLOW_INSECURE_HTTP is set to an explicit truthy value."""
    return str(config.get(ALLOW_INSECURE_HTTP_ENV, "")).strip().lower() in _TRUTHY_ENV_VALUES


def _origin(url: str) -> tuple[str, str, int]:
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port or (443 if scheme == "https" else 80)
    return scheme, host, port


def _same_origin(first_url: str, second_url: str) -> bool:
    try:
        return _origin(first_url) == _origin(second_url)
    except ValueError:
        return False


def validate_api_base_url(api_base: str, *, allow_insecure_http: bool = False) -> str:
    """Return the normalized base URL or raise ValueError.

    ``https://`` is always accepted. ``http://`` is accepted only for
    loopback hosts (localhost / 127.0.0.1 / ::1) and only when
    ``allow_insecure_http`` is set explicitly. Credentials embedded in the
    URL, whitespace and malformed ports are rejected. Error messages are
    fixed strings: they never echo the URL (or anything secret-like) back.
    """
    raw = (api_base or "").strip()
    if not raw or any(char.isspace() or ord(char) < 0x20 for char in raw):
        raise ValueError("API_BASE_URL is empty or malformed")
    try:
        parsed = urlsplit(raw)
        _ = parsed.port  # raises ValueError on a malformed/out-of-range port
    except ValueError as exc:
        raise ValueError("API_BASE_URL is malformed") from exc
    if parsed.username or parsed.password:
        raise ValueError("API_BASE_URL must not contain credentials")
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("API_BASE_URL has no host")
    if scheme == "https":
        return raw.rstrip("/")
    if scheme == "http" and allow_insecure_http and host in _LOCAL_HTTP_HOSTS:
        return raw.rstrip("/")
    raise ValueError(
        "API_BASE_URL must use https:// (http://localhost or http://127.0.0.1 "
        "is allowed only with ALLOW_INSECURE_HTTP=1)"
    )


class _NoCrossOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects only within the original origin.

    urllib forwards custom headers (including ``Authorization``) across
    redirects by default, which would leak the device Bearer token to a
    third-party host or downgrade it to plain HTTP. Returning None stops
    the redirect; urlopen then raises HTTPError and the send fails closed.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _same_origin(req.full_url, newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoCrossOriginRedirectHandler())


# ---------------------------------------------------------------------------
# Windows sampling via ctypes (no PowerShell subprocess).
# ---------------------------------------------------------------------------
def _process_name(kernel32, pid: int) -> str:
    """Executable name of a process via QueryFullProcessImageNameW."""
    if not pid:
        return "Unknown"
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return "Unknown"
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return Path(buffer.value).stem or "Unknown"
        return "Unknown"
    finally:
        kernel32.CloseHandle(handle)


def collect_windows_sample() -> tuple[str, int] | None:
    """Return ``(foreground process name, idle seconds)`` or None off Windows."""
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LastInputInfo)]
        user32.GetLastInputInfo.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.GetTickCount.restype = wintypes.DWORD

        hwnd = user32.GetForegroundWindow()
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = _process_name(kernel32, pid.value)

        info = _LastInputInfo()
        info.cbSize = ctypes.sizeof(_LastInputInfo)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return name, 0
        tick = kernel32.GetTickCount() & 0xFFFFFFFF
        return name, unsigned_idle_seconds(tick, info.dwTime)
    except (OSError, AttributeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Upload and offline queue.
# ---------------------------------------------------------------------------
def send_report(
    api_base: str,
    token: str,
    payload: dict,
    *,
    timeout: int = 20,
    allow_insecure_http: bool = False,
) -> bool:
    """POST one report; True only on a 2xx answer.

    The base URL is re-validated on every send and redirects are followed
    only within the original origin, so the Bearer token can never be
    forwarded to a third-party host or downgraded to plain HTTP.
    """
    try:
        base = validate_api_base_url(api_base, allow_insecure_http=allow_insecure_http)
    except ValueError as exc:
        print(f"[agent] refusing to send: {exc}", file=sys.stderr)
        return False
    url = base + REPORTS_PATH
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=utf-8",
        },
    )
    try:
        with _build_opener().open(request, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def flush_queue(
    api_base: str, token: str, queue: OfflineQueue, *, allow_insecure_http: bool = False
) -> bool:
    """Retry queued reports; stop at the first failure and keep the rest."""
    pending = queue.load()
    if not pending:
        return True
    for index, item in enumerate(pending):
        if not send_report(api_base, token, item, allow_insecure_http=allow_insecure_http):
            queue.replace(pending[index:])
            return False
    queue.clear()
    return True


def sync_report(
    api_base: str,
    token: str,
    queue: OfflineQueue,
    payload: dict,
    *,
    allow_insecure_http: bool = False,
) -> bool:
    """Send queued reports first, then the current snapshot."""
    if not flush_queue(api_base, token, queue, allow_insecure_http=allow_insecure_http):
        queue.append(payload)
        return False
    if send_report(api_base, token, payload, allow_insecure_http=allow_insecure_http):
        return True
    queue.append(payload)
    return False


# ---------------------------------------------------------------------------
# Sampling and syncing cycles.
# ---------------------------------------------------------------------------
def sample_tick(config: dict[str, str], *, now: datetime | None = None) -> dict | None:
    """One sampling cycle: accumulate foreground time, build today's payload."""
    moment = now or datetime.now().astimezone()
    sample = collect_windows_sample()
    if sample is None:
        print("[agent] foreground sampling is only available on Windows", file=sys.stderr)
        return None
    app_name, idle_seconds = sample

    sample_interval = int(
        config.get("SAMPLE_INTERVAL_SECONDS", DEFAULT_SAMPLE_INTERVAL_SECONDS)
    )
    state_path = Path(config.get("STATE_FILE") or SCRIPT_DIR / "state.json")
    state = roll_day(load_state(state_path), moment.date())
    # Wall time since the previous sample, capped so a laptop sleep does
    # not dump hours into one application.
    elapsed = elapsed_since(state.get("last_sampled_at"), moment, fallback=sample_interval)
    counted = screen_seconds(
        clamp_elapsed(elapsed, sample_interval),
        idle_seconds,
        int(config.get("IDLE_THRESHOLD_SECONDS", DEFAULT_IDLE_THRESHOLD_SECONDS)),
    )
    record_sample(state["apps"], app_name, counted)
    state["last_sampled_at"] = moment.isoformat()
    save_state(state_path, state)

    return build_payload(state["apps"], collected_at=moment, local_date=moment.date())


def sync_tick(config: dict[str, str], payload: dict) -> bool:
    """Send the payload after the offline queue (or print it in dry-run)."""
    if config.get("_DRY_RUN") == "1":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return True
    api_base = config.get("API_BASE_URL", "").strip()
    token = config.get("DEVICE_TOKEN", "").strip()
    if not api_base or not token:
        print("[agent] API_BASE_URL and DEVICE_TOKEN are required in .env", file=sys.stderr)
        return False
    allow_http = env_allows_insecure_http(config)
    try:
        validated_base = validate_api_base_url(api_base, allow_insecure_http=allow_http)
    except ValueError as exc:
        # Never queue against a rejected base URL: every retry would fail
        # the same way and the offline queue would only grow.
        print(f"[agent] {exc}", file=sys.stderr)
        return False
    queue = OfflineQueue(config.get("QUEUE_FILE") or SCRIPT_DIR / "queue.json")
    if sync_report(validated_base, token, queue, payload, allow_insecure_http=allow_http):
        print(f"[agent] synced: {payload['total_screen_time_seconds']}s, queue=0")
        return True
    print(
        f"[agent] server unavailable, queued report (queue={len(queue)})",
        file=sys.stderr,
    )
    return False


def tick(config: dict[str, str], *, now: datetime | None = None) -> dict | None:
    """One full cycle (sample + sync); used by ``--once`` and ``--dry-run``."""
    payload = sample_tick(config, now=now)
    if payload is not None:
        sync_tick(config, payload)
    return payload


def run_forever(config: dict[str, str], sample_interval: int, sync_interval: int) -> None:
    """Sample every ``sample_interval`` seconds, sync every ``sync_interval``."""
    next_sync_at = 0.0  # the first cycle syncs immediately
    while True:
        try:
            payload = sample_tick(config)
            if payload is not None and time.monotonic() >= next_sync_at:
                sync_tick(config, payload)
                next_sync_at = time.monotonic() + sync_interval
        except Exception as exc:  # noqa: BLE001 # watchdog: one bad cycle must never kill the agent
            print(f"[agent] cycle failed: {exc}", file=sys.stderr)
        time.sleep(max(1, sample_interval))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Windows 11 Screen Time agent")
    parser.add_argument("--env", default=str(SCRIPT_DIR / ".env"), help="path to .env")
    parser.add_argument("--once", action="store_true", help="run one cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="print payload only")
    args = parser.parse_args(argv)

    config = read_config(args.env)
    config["_DRY_RUN"] = "1" if args.dry_run else "0"
    config.setdefault("STATE_FILE", str(SCRIPT_DIR / "state.json"))
    config.setdefault("QUEUE_FILE", str(SCRIPT_DIR / "queue.json"))
    sample_interval = int(
        config.get("SAMPLE_INTERVAL_SECONDS", DEFAULT_SAMPLE_INTERVAL_SECONDS)
    )
    sync_interval = int(config.get("SYNC_INTERVAL_SECONDS", DEFAULT_SYNC_INTERVAL_SECONDS))

    if args.once or args.dry_run:
        tick(config)
        return 0
    print(
        f"[agent] starting: sample every {sample_interval}s, "
        f"sync every {sync_interval}s"
    )
    run_forever(config, sample_interval, sync_interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
