#!/usr/bin/env python3
"""Windows 11 Screen Time agent: one script, one JSON format, one token.

Reads settings from a local ``.env`` file next to the script (no baked-in
addresses or keys), samples the foreground app while respecting idle time,
keeps a daily accumulator, and POSTs the same clean JSON the iPhone
Shortcut sends to ``POST /api/v1/screen-time/reports`` with
``Authorization: Bearer <DEVICE_TOKEN>``. If the server is unreachable the
report goes into a local JSON offline queue and is retried on the next
sync.

Usage:
    python screen_time_agent.py            # run forever (Task Scheduler / manual)
    python screen_time_agent.py --once     # one collection + sync, then exit
    python screen_time_agent.py --dry-run  # print the payload, no network
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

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
DEFAULT_SYNC_INTERVAL_SECONDS = 60

POWERSHELL_SAMPLER = r"""
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class PaiOsWin32 {
    [StructLayout(LayoutKind.Sequential)]
    public struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
    [DllImport("user32.dll")] public static extern bool GetLastInputInfo(ref LASTINPUTINFO plii);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
}
"@
$lli = New-Object PaiOsWin32+LASTINPUTINFO
$lli.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($lli)
[void][PaiOsWin32]::GetLastInputInfo([ref]$lli)
$idleMs = [Environment]::TickCount - $lli.dwTime
$hwnd = [PaiOsWin32]::GetForegroundWindow()
$procId = [uint32]0
[void][PaiOsWin32]::GetWindowThreadProcessId($hwnd, [ref]$procId)
$name = "Unknown"
if ($procId -gt 0) {
    $proc = Get-Process -Id $procId -ErrorAction SilentlyContinue
    if ($proc) { $name = $proc.ProcessName }
}
Write-Output ($name + "`t" + [int64][math]::Max(0, $idleMs))
"""


def collect_windows_sample() -> tuple[str, int] | None:
    """Return ``(foreground process name, idle seconds)`` or None off Windows."""
    if sys.platform != "win32":
        return None
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", POWERSHELL_SAMPLER],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    name, _, idle_ms = lines[-1].partition("\t")
    try:
        idle_seconds = max(0, int(idle_ms) // 1000)
    except ValueError:
        idle_seconds = 0
    return (name.strip() or "Unknown", idle_seconds)


def send_report(api_base: str, token: str, payload: dict, *, timeout: int = 20) -> bool:
    """POST one report; True only on a 2xx answer."""
    url = api_base.rstrip("/") + REPORTS_PATH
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
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return 200 <= response.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def flush_queue(api_base: str, token: str, queue: OfflineQueue) -> bool:
    """Retry queued reports; stop at the first failure and keep the rest."""
    pending = queue.load()
    if not pending:
        return True
    for index, item in enumerate(pending):
        if not send_report(api_base, token, item):
            queue.replace(pending[index:])
            return False
    queue.clear()
    return True


def sync_report(
    api_base: str, token: str, queue: OfflineQueue, payload: dict
) -> bool:
    """Send queued reports first, then the current snapshot."""
    if not flush_queue(api_base, token, queue):
        queue.append(payload)
        return False
    if send_report(api_base, token, payload):
        return True
    queue.append(payload)
    return False


def tick(config: dict[str, str], *, now: datetime | None = None) -> dict | None:
    """One collect + accumulate + sync cycle; returns the payload (or None)."""
    moment = now or datetime.now().astimezone()
    sample = collect_windows_sample()
    if sample is None:
        print("[agent] foreground sampling is only available on Windows", file=sys.stderr)
        return None
    app_name, idle_seconds = sample

    state_path = Path(config.get("STATE_FILE") or SCRIPT_DIR / "state.json")
    state = roll_day(load_state(state_path), moment.date())
    elapsed = int(config.get("_ELAPSED_SECONDS", DEFAULT_SYNC_INTERVAL_SECONDS))
    counted = screen_seconds(
        elapsed,
        idle_seconds,
        int(config.get("IDLE_THRESHOLD_SECONDS", DEFAULT_IDLE_THRESHOLD_SECONDS)),
    )
    record_sample(state["apps"], app_name, counted)
    save_state(state_path, state)

    payload = build_payload(
        state["apps"], collected_at=moment, local_date=moment.date()
    )
    if config.get("_DRY_RUN") == "1":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return payload

    api_base = config.get("API_BASE_URL", "").strip()
    token = config.get("DEVICE_TOKEN", "").strip()
    if not api_base or not token:
        print("[agent] API_BASE_URL and DEVICE_TOKEN are required in .env", file=sys.stderr)
        return payload
    queue = OfflineQueue(config.get("QUEUE_FILE") or SCRIPT_DIR / "queue.json")
    if sync_report(api_base, token, queue, payload):
        print(f"[agent] synced: {payload['total_screen_time_seconds']}s, queue=0")
    else:
        print(
            f"[agent] server unavailable, queued report (queue={len(queue)})",
            file=sys.stderr,
        )
    return payload


def run_forever(config: dict[str, str], interval: int) -> None:
    last_tick = time.monotonic()
    while True:
        started = time.monotonic()
        config["_ELAPSED_SECONDS"] = str(
            max(1, int(round(started - last_tick)))
        )
        last_tick = started
        try:
            tick(config)
        except Exception as exc:  # never die on a single bad cycle
            print(f"[agent] cycle failed: {exc}", file=sys.stderr)
        time.sleep(max(1, interval))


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
    interval = int(config.get("SYNC_INTERVAL_SECONDS", DEFAULT_SYNC_INTERVAL_SECONDS))

    if args.once or args.dry_run:
        config["_ELAPSED_SECONDS"] = str(interval)
        tick(config)
        return 0
    print(f"[agent] starting, sync every {interval}s")
    run_forever(config, interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
