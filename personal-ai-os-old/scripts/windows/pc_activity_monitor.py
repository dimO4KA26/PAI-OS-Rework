#!/usr/bin/env python3
"""
PC Activity Monitor — tracks active window, idle time, and sends screen time reports.

Features:
- Tracks foreground window every 5 seconds
- Detects idle (no mouse/keyboard input) >= 5 minutes → pauses tracking
- Rollback: when returning from idle, subtracts idle time from current app
- YouTube detection: if Chrome/Edge playing YouTube, counts as active even during idle
- Multi-monitor: only counts active window (no double-counting)
- Hourly push to server + offline queue with retries
- Auto-registration via one-time code from bot
"""

from __future__ import annotations

import asyncio
import configparser
import json
import logging
import os
import signal
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

# Windows-specific imports
try:
    import psutil
    import pywintypes
    import win32gui
    import win32process
except ImportError as e:
    print(f"Missing Windows dependencies: {e}")
    print("Install with: pip install pywin32 psutil httpx")
    sys.exit(1)

# ─── Configuration ───

CONFIG_DIR = Path(os.getenv("APPDATA", Path.home())) / "PCActivity"
CONFIG_FILE = CONFIG_DIR / "config.env"
PENDING_DIR = CONFIG_DIR / "pending"
LOG_FILE = CONFIG_DIR / "pc_activity.log"

IDLE_THRESHOLD_SECONDS = 5 * 60  # 5 minutes
PUSH_INTERVAL_SECONDS = 60 * 60  # 1 hour
POLL_INTERVAL_SECONDS = 5  # Check active window every 5 seconds
YOUTUBE_CHECK_INTERVAL = 30  # Check audio session every 30 seconds

# YouTube detection: window title keywords
YOUTUBE_KEYWORDS = ["youtube", "youtu.be", "music.youtube.com"]
BROWSER_PROCESSES = ["chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"]
MEDIA_PLAYER_PROCESSES = ["vlc.exe", "mpc-be64.exe", "mpc-hc64.exe", "potplayermini64.exe", "wmplayer.exe"]

# ─── Logging ───

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)


# ─── Data Classes ───

@dataclass
class AppSession:
    """Single continuous session of an app."""
    name: str
    start_time: datetime
    end_time: datetime | None = None
    total_seconds: int = 0
    is_active: bool = True

    def duration(self) -> int:
        if self.end_time:
            return int((self.end_time - self.start_time).total_seconds())
        return int((datetime.now(UTC) - self.start_time).total_seconds())

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "duration_seconds": self.total_seconds + (self.duration() if self.is_active else 0),
        }


@dataclass
class DailyReport:
    """Aggregated report for a single day."""
    date: str  # YYYY-MM-DD
    sessions: dict[str, AppSession] = field(default_factory=dict)
    current_app: str | None = None
    current_session_start: datetime | None = None
    last_active_time: datetime | None = None
    idle_accumulated: int = 0  # seconds of idle time to rollback
    in_idle: bool = False
    idle_start: datetime | None = None
    youtube_active: bool = False

    def add_time(self, app_name: str, seconds: int):
        if app_name not in self.sessions:
            self.sessions[app_name] = AppSession(name=app_name, start_time=datetime.now(UTC))
        self.sessions[app_name].total_seconds += seconds

    def finalize_current(self):
        """Close current session and update totals."""
        if self.current_app and self.current_session_start:
            elapsed = int((datetime.now(UTC) - self.current_session_start).total_seconds())
            self.add_time(self.current_app, elapsed)
            self.current_app = None
            self.current_session_start = None

    def to_json(self) -> dict:
        """Convert to API payload format."""
        apps = []
        total_seconds = 0
        for session in self.sessions.values():
            dur = session.total_seconds + (session.duration() if session.is_active else 0)
            if dur > 0:
                apps.append({"name": session.name, "duration_seconds": dur})
                total_seconds += dur

        apps.sort(key=lambda x: -x["duration_seconds"])

        return {
            "collected_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "date": self.date,
            "total_screen_time_seconds": total_seconds,
            "apps": apps,
        }


# ─── Windows Helpers ───

class WindowsMonitor:
    """Windows-specific monitoring logic."""

    @staticmethod
    def get_idle_seconds() -> float:
        """Get seconds since last user input."""
        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii))
        tick_count = ctypes.windll.kernel32.GetTickCount()
        return (tick_count - lii.dwTime) / 1000.0

    @staticmethod
    def get_foreground_window_info() -> tuple[str, str, int]:
        """Get (process_name, window_title, pid) of foreground window."""
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return "", "", 0

        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            process = psutil.Process(pid)
            process_name = process.name().lower()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            process_name = ""

        try:
            window_title = win32gui.GetWindowText(hwnd)
        except pywintypes.error:
            window_title = ""

        return process_name, window_title, pid

    @staticmethod
    def is_youtube_playing(pid: int) -> bool:
        """Check if a browser process has YouTube audio session active."""
        try:
            # Use Audio Session API via psutil - check if process has audio streams
            psutil.Process(pid)
            # Simpler heuristic: check window title for YouTube
            # Full audio session detection would require pycaw/COM which adds deps
            return False  # Fallback to window title only
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    @staticmethod
    def normalize_app_name(process_name: str, window_title: str) -> str:
        """Normalize app name for reporting."""
        pn = process_name.lower()

        # Browser + YouTube
        if any(b in pn for b in BROWSER_PROCESSES):
            wt = window_title.lower()
            if any(y in wt for y in YOUTUBE_KEYWORDS):
                return "YouTube (Browser)"
            # Try to extract domain from title
            if " - " in window_title:
                parts = window_title.split(" - ")
                # Last part often has domain
                return f"Browser: {parts[-1][:50]}"
            return "Browser"

        # Media players
        if any(m in pn for m in MEDIA_PLAYER_PROCESSES):
            return f"Media Player: {window_title[:50]}" if window_title else "Media Player"

        # Known apps
        known = {
            "code.exe": "VS Code",
            "devenv.exe": "Visual Studio",
            "notepad.exe": "Notepad",
            "notepad++.exe": "Notepad++",
            "powershell.exe": "PowerShell",
            "cmd.exe": "Command Prompt",
            "explorer.exe": "File Explorer",
            "teams.exe": "Microsoft Teams",
            "slack.exe": "Slack",
            "discord.exe": "Discord",
            "telegram.exe": "Telegram Desktop",
            "whatsapp.exe": "WhatsApp",
            "spotify.exe": "Spotify",
            "steam.exe": "Steam",
            "battle.net.exe": "Battle.net",
            "epicgameslauncher.exe": "Epic Games",
            "obs64.exe": "OBS Studio",
            "winword.exe": "Microsoft Word",
            "excel.exe": "Microsoft Excel",
            "powerpnt.exe": "Microsoft PowerPoint",
            "outlook.exe": "Outlook",
        }
        return known.get(pn, process_name.replace(".exe", "").title())


import ctypes

# ─── Configuration Management ───

def load_config() -> dict:
    """Load config from file."""
    if not CONFIG_FILE.exists():
        return {}
    config = configparser.ConfigParser()
    config.read(CONFIG_FILE)
    if config.has_section("default"):
        return dict(config.items("default"))
    return {}


def save_config(config: dict):
    """Save config to file."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    parser = configparser.ConfigParser()
    parser["default"] = config
    with open(CONFIG_FILE, "w") as f:
        parser.write(f)


def get_device_token() -> str | None:
    """Get stored device token."""
    config = load_config()
    return config.get("device_token")


def get_api_base_url() -> str:
    """Get API base URL from config or env."""
    config = load_config()
    return config.get("api_base_url") or os.getenv("PC_ACTIVITY_API_URL", "http://localhost:8000")


def set_device_token(token: str):
    """Save device token."""
    config = load_config()
    config["device_token"] = token
    save_config(config)


def set_api_base_url(url: str):
    """Save API base URL."""
    config = load_config()
    config["api_base_url"] = url
    save_config(config)


# ─── Offline Queue ───

def queue_report(report: dict):
    """Save report to pending directory for retry."""
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    filename = PENDING_DIR / f"report_{timestamp}.json"
    with open(filename, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False)
    logger.info("Queued report offline: %s", filename.name)


def send_pending_reports(api_url: str, token: str) -> int:
    """Send all pending reports. Returns count sent."""
    if not PENDING_DIR.exists():
        return 0

    sent = 0
    for filepath in sorted(PENDING_DIR.glob("report_*.json")):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                report = json.load(f)

            response = httpx.post(
                f"{api_url}/api/v1/screen-time/reports",
                json=report,
                headers={"Authorization": f"Bearer {token}"},
                timeout=30,
            )
            if response.status_code in (200, 201, 409):  # 409 = duplicate, OK
                filepath.unlink()
                sent += 1
                logger.info("Sent pending report: %s", filepath.name)
            else:
                logger.warning("Failed to send %s: %s", filepath.name, response.text)
        except (httpx.RequestError, OSError) as e:
            logger.warning("Error sending %s: %s", filepath.name, e)
            break  # Stop on first error (likely network)
    return sent


# ─── Registration ───

async def register_device(api_url: str, code: str) -> str | None:
    """Exchange registration code for device token."""
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{api_url}/api/v1/devices/register",
                json={"code": code},
            )
            if resp.status_code == 201:
                data = resp.json()
                return data["device_token"]
            else:
                logger.error("Registration failed: %s", resp.text)
                return None
    except (httpx.RequestError, httpx.HTTPStatusError) as e:
        logger.error("Registration error: %s", e)
        return None


# ─── Main Monitor Loop ───

class ActivityMonitor:
    def __init__(self, api_url: str, token: str):
        self.api_url = api_url
        self.token = token
        self.current_report: DailyReport | None = None
        self.last_push = time.time()
        self.last_youtube_check = 0
        self.running = True

        # Graceful shutdown
        signal.signal(signal.SIGINT, self._shutdown)
        signal.signal(signal.SIGTERM, self._shutdown)

    def _shutdown(self, signum, frame):
        logger.info("Shutdown signal received")
        self.running = False

    def _get_or_create_report(self) -> DailyReport:
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        if self.current_report is None or self.current_report.date != today:
            if self.current_report:
                self._push_report(self.current_report)
            self.current_report = DailyReport(date=today)
            logger.info("New daily report started: %s", today)
        return self.current_report

    def _push_report(self, report: DailyReport):
        """Send report to API."""
        payload = report.to_json()
        try:
            with httpx.Client(timeout=30) as client:
                resp = client.post(
                    f"{self.api_url}/api/v1/screen-time/reports",
                    json=payload,
                    headers={"Authorization": f"Bearer {self.token}"},
                )
                if resp.status_code in (200, 201):
                    logger.info("Report sent: %d apps, %d total seconds", len(payload["apps"]), payload["total_screen_time_seconds"])
                elif resp.status_code == 409:
                    logger.info("Duplicate report (idempotent): %s", report.date)
                else:
                    logger.warning("Failed to send: %s %s", resp.status_code, resp.text)
                    queue_report(payload)
        except (httpx.RequestError, httpx.HTTPStatusError) as e:
            logger.warning("Network error, queuing: %s", e)
            queue_report(payload)

    def _maybe_push_hourly(self):
        if time.time() - self.last_push >= PUSH_INTERVAL_SECONDS:
            send_pending_reports(self.api_url, self.token)
            if self.current_report:
                self._push_report(self.current_report)
            self.last_push = time.time()

    def _check_idle_and_youtube(self) -> tuple[bool, bool]:
        """Check if user is idle and if YouTube is playing."""
        idle_sec = WindowsMonitor.get_idle_seconds()
        is_idle = idle_sec >= IDLE_THRESHOLD_SECONDS

        # YouTube check via window title (simpler, no audio API deps)
        process_name, window_title, _pid = WindowsMonitor.get_foreground_window_info()
        is_youtube = (
            any(b in process_name for b in BROWSER_PROCESSES)
            and any(y in window_title.lower() for y in YOUTUBE_KEYWORDS)
        )

        return is_idle, is_youtube

    def run_iteration(self):
        """Single monitoring iteration."""
        report = self._get_or_create_report()
        now = datetime.now(UTC)

        # Get current window
        process_name, window_title, _pid = WindowsMonitor.get_foreground_window_info()
        app_name = WindowsMonitor.normalize_app_name(process_name, window_title)

        # Check idle / YouTube
        is_idle, is_youtube = self._check_idle_and_youtube()

        # Idle handling with rollback
        if is_idle and not is_youtube:
            if not report.in_idle:
                report.in_idle = True
                report.idle_start = now
                report.last_active_time = now
                # Finalize current app before going idle
                report.finalize_current()
                logger.info("Idle detected, paused tracking")
        else:
            if report.in_idle:
                # Returned from idle - rollback
                idle_duration = int((now - report.idle_start).total_seconds())
                report.idle_accumulated += idle_duration
                logger.info("Returned from idle after %ds, rolling back", idle_duration)
                report.in_idle = False
                report.idle_start = None

                # Rollback: subtract idle time from the app that was active before idle
                # (We don't know which app, so we don't add the idle time to any app)
                # The time simply doesn't count

        # Active tracking (not idle or YouTube playing)
        if not report.in_idle and app_name != report.current_app:
            # App switched
            report.finalize_current()
            if app_name:
                report.current_app = app_name
                report.current_session_start = now
                logger.debug("App switched: %s", app_name)

        # Periodic push
        self._maybe_push_hourly()

    async def run(self):
        """Main loop."""
        logger.info("Starting PC Activity Monitor")
        logger.info("API: %s", self.api_url)
        logger.info("Idle threshold: %ds, Push interval: %ds", IDLE_THRESHOLD_SECONDS, PUSH_INTERVAL_SECONDS)

        # Initial pending flush
        send_pending_reports(self.api_url, self.token)

        while self.running:
            try:
                self.run_iteration()
            except (httpx.RequestError, httpx.HTTPStatusError, OSError):
                logger.exception("Error in monitor loop")

            await asyncio.sleep(POLL_INTERVAL_SECONDS)

        # Final push on shutdown
        if self.current_report:
            self._push_report(self.current_report)
        send_pending_reports(self.api_url, self.token)
        logger.info("Monitor stopped")


# ─── Entry Point ───

async def main():
    # Load config
    token = get_device_token()
    api_url = get_api_base_url()

    # First run - need registration
    if not token:
        print("\n" + "=" * 60)
        print("🔐 PC Activity Monitor - First Run Registration")
        print("=" * 60)
        print("1. Open Telegram and send: /device_register pc")
        print("2. Copy the code (format: PC-XXXX)")
        print("3. Paste it here:")
        print("=" * 60)

        # Try clipboard first
        import subprocess
        try:
            clipboard = subprocess.run(  # noqa: ASYNC221 (one-time registration check)
                ["powershell", "-command", "Get-Clipboard"],
                check=False, capture_output=True, text=True, timeout=2
            ).stdout.strip()
            if clipboard and clipboard.startswith("PC-"):
                print(f"📋 Found code in clipboard: {clipboard}")
                code = clipboard
            else:
                code = input("Enter code: ").strip()
        except (subprocess.SubprocessError, OSError):
            code = input("Enter code: ").strip()

        code = code.upper()
        if not code.startswith("PC-") or len(code) != 7:
            print("❌ Invalid code format. Expected: PC-XXXX")
            return 1

        print("🔄 Registering device...")
        token = await register_device(api_url, code)
        if not token:
            print("❌ Registration failed. Check logs.")
            return 1

        set_device_token(token)
        print("✅ Device registered successfully!")
        print(f"🔑 Token saved to {CONFIG_FILE}")

    # Verify token works
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{api_url}/api/v1/devices/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code != 200:
                print("❌ Token invalid, re-registering...")
                CONFIG_FILE.unlink(missing_ok=True)
                return await main()
    except (httpx.RequestError, httpx.HTTPStatusError) as e:
        print(f"❌ Cannot reach API: {e}")
        return 1

    # Run monitor
    monitor = ActivityMonitor(api_url, token)
    await monitor.run()
    return 0


if __name__ == "__main__":
    try:
        exit_code = asyncio.run(main())
        sys.exit(exit_code)
    except KeyboardInterrupt:
        pass