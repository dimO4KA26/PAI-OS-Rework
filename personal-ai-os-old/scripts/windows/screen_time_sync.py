#!/usr/bin/env python3
"""Windows Screen Time Sync Script.

Monitors an iCloud-synced folder for pending Screen Time JSON reports
and uploads them to the Personal AI OS server.

Configuration:
    - Reads from config.env (or .env) in the same directory
    - Required: API_BASE_URL, DEVICE_TOKEN
    - Optional: PENDING_DIR, PROCESSED_DIR, LOG_LEVEL, RETRY_DELAY, MAX_RETRIES

Usage:
    python screen_time_sync.py              # Run once
    python screen_time_sync.py --daemon     # Run continuously
    python screen_time_sync.py --install    # Install as Windows Task Scheduler task
    python screen_time_sync.py --uninstall  # Remove scheduled task
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import signal
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

# ─── Configuration ───

SCRIPT_DIR = Path(__file__).parent.absolute()
CONFIG_FILE = SCRIPT_DIR / "config.env"

DEFAULT_CONFIG = {
    "API_BASE_URL": "https://89-168-122-242.sslip.io",
    "DEVICE_TOKEN": "",
    "PENDING_DIR": str(Path.home() / "iCloudDrive" / "ScreenTime" / "pending"),
    "PROCESSED_DIR": str(Path.home() / "iCloudDrive" / "ScreenTime" / "processed"),
    "FAILED_DIR": str(Path.home() / "iCloudDrive" / "ScreenTime" / "failed"),
    "LOG_LEVEL": "INFO",
    "RETRY_DELAY": "30",
    "MAX_RETRIES": "3",
    "REQUEST_TIMEOUT": "30",
    "POLL_INTERVAL": "60",  # seconds between folder checks in daemon mode
}

# ─── Logging Setup ───


def setup_logging(level: str) -> logging.Logger:
    """Configure logging."""
    log_level = getattr(logging, level.upper(), logging.INFO)
    logger = logging.getLogger("screen_time_sync")
    logger.setLevel(log_level)

    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(log_level)
    console_format = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    console_handler.setFormatter(console_format)
    logger.addHandler(console_handler)

    # File handler
    log_file = SCRIPT_DIR / "screen_time_sync.log"
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(log_level)
    file_format = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler.setFormatter(file_format)
    logger.addHandler(file_handler)

    return logger


# ─── Configuration Loading ───


def load_config() -> dict[str, str]:
    """Load configuration from config.env file."""
    config = DEFAULT_CONFIG.copy()

    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, value = line.split("=", 1)
                    config[key.strip()] = value.strip()

    # Environment variables override config file
    for key in config:
        env_value = os.environ.get(f"SCREEN_TIME_{key}")
        if env_value:
            config[key] = env_value

    return config


def validate_config(config: dict[str, str], logger: logging.Logger) -> bool:
    """Validate required configuration."""
    if not config["DEVICE_TOKEN"]:
        logger.error("DEVICE_TOKEN not configured. Set it in config.env or SCREEN_TIME_DEVICE_TOKEN env var.")
        return False

    if not config["API_BASE_URL"]:
        logger.error("API_BASE_URL not configured.")
        return False

    # Ensure directories exist
    for dir_key in ["PENDING_DIR", "PROCESSED_DIR", "FAILED_DIR"]:
        dir_path = Path(config[dir_key])
        try:
            dir_path.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.error("Failed to create directory %s: %s", dir_path, e)
            return False

    return True


# ─── Core Sync Logic ───


def compute_idempotency_key(report: dict[str, Any]) -> str:
    """Compute idempotency key from report data.

    Uses device_token hash + collected_at + hash of apps array.
    """
    token_hash = hashlib.sha256(config["DEVICE_TOKEN"].encode()).hexdigest()[:16]
    collected = report.get("collected_at", "")
    apps_hash = hashlib.sha256(json.dumps(report.get("apps", []), sort_keys=True).encode()).hexdigest()[:16]
    return f"{token_hash}:{collected}:{apps_hash}"


def validate_report(report: dict[str, Any], logger: logging.Logger) -> bool:
    """Validate report structure."""
    required_fields = ["collected_at", "date", "total_screen_time_seconds", "apps"]
    for field in required_fields:
        if field not in report:
            logger.warning("Missing required field: %s", field)
            return False

    if not isinstance(report["apps"], list):
        logger.warning("'apps' must be a list")
        return False

    for app in report["apps"]:
        if not isinstance(app, dict) or "name" not in app or "duration_seconds" not in app:
            logger.warning("Invalid app entry: %s", app)
            return False
        if not isinstance(app["duration_seconds"], int) or app["duration_seconds"] < 0:
            logger.warning("Invalid duration_seconds: %s", app)
            return False

    if not isinstance(report["total_screen_time_seconds"], int) or report["total_screen_time_seconds"] < 0:
        logger.warning("Invalid total_screen_time_seconds: %s", report["total_screen_time_seconds"])
        return False

    return True


async def upload_report(
    client: httpx.AsyncClient,
    report: dict[str, Any],
    config: dict[str, str],
    logger: logging.Logger,
) -> tuple[bool, str | None]:
    """Upload a single report to the server.

    Returns (success, report_id_or_error).
    """
    url = f"{config['API_BASE_URL']}/api/v1/screen-time/reports"
    headers = {
        "Authorization": f"Bearer {config['DEVICE_TOKEN']}",
        "Content-Type": "application/json",
    }

    try:
        response = await client.post(url, json=report, headers=headers, timeout=float(config["REQUEST_TIMEOUT"]))

        if response.status_code == 201:
            data = response.json()
            report_id = data.get("id")
            logger.info("Successfully uploaded report ID %s", report_id)
            return True, str(report_id) if report_id else "unknown"

        if response.status_code == 401:
            logger.error("Authentication failed (401). Check DEVICE_TOKEN.")
            return False, "auth_failed"

        if response.status_code == 409:
            # Conflict - duplicate report (idempotent)
            logger.info("Duplicate report (409), treating as success")
            return True, "duplicate"

        logger.error("Upload failed with status %d: %s", response.status_code, response.text)
        return False, f"http_{response.status_code}"

    except httpx.TimeoutException:
        logger.warning("Request timeout")
        return False, "timeout"
    except httpx.NetworkError as e:
        logger.warning("Network error: %s", e)
        return False, "network_error"
    except Exception as e:
        logger.exception("Unexpected error during upload: %s", e)
        return False, f"error: {e}"


async def process_pending_files(config: dict[str, str], logger: logging.Logger) -> tuple[int, int]:
    """Process all pending JSON files in the pending directory.

    Returns (success_count, failed_count).
    """
    pending_dir = Path(config["PENDING_DIR"])
    processed_dir = Path(config["PROCESSED_DIR"])
    failed_dir = Path(config["FAILED_DIR"])

    json_files = sorted(pending_dir.glob("*.json"))
    if not json_files:
        logger.debug("No pending files found")
        return 0, 0

    logger.info("Found %d pending file(s)", len(json_files))

    success_count = 0
    failed_count = 0

    async with httpx.AsyncClient() as client:
        for json_file in json_files:
            logger.info("Processing %s", json_file.name)

            # Read and validate report
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    report = json.load(f)
            except json.JSONDecodeError as e:
                logger.error("Invalid JSON in %s: %s", json_file.name, e)
                # Move to failed
                dest = failed_dir / json_file.name
                json_file.rename(dest)
                failed_count += 1
                continue

            if not validate_report(report, logger):
                logger.error("Invalid report structure in %s", json_file.name)
                dest = failed_dir / json_file.name
                json_file.rename(dest)
                failed_count += 1
                continue

            # Upload with retries
            max_retries = int(config["MAX_RETRIES"])
            retry_delay = int(config["RETRY_DELAY"])

            for attempt in range(max_retries + 1):
                success, result = await upload_report(client, report, config, logger)

                if success:
                    # Move to processed
                    dest = processed_dir / json_file.name
                    json_file.rename(dest)
                    logger.info("Moved %s to processed", json_file.name)
                    success_count += 1
                    break

                if attempt < max_retries:
                    logger.info("Retrying in %d seconds (attempt %d/%d)...", retry_delay, attempt + 1, max_retries)
                    await asyncio.sleep(retry_delay)
                else:
                    # All retries exhausted
                    logger.error("Failed to upload %s after %d attempts", json_file.name, max_retries + 1)
                    dest = failed_dir / f"{json_file.stem}_failed_{datetime.now().strftime('%Y%m%d_%H%M%S')}{json_file.suffix}"
                    json_file.rename(dest)
                    failed_count += 1

    return success_count, failed_count


# ─── Daemon Mode ───

import asyncio


async def run_daemon(config: dict[str, str], logger: logging.Logger) -> None:
    """Run continuous monitoring daemon."""
    poll_interval = int(config["POLL_INTERVAL"])
    logger.info("Starting daemon mode (poll interval: %ds)", poll_interval)

    shutdown_event = asyncio.Event()

    def signal_handler(signum, frame):
        logger.info("Received signal %d, shutting down...", signum)
        shutdown_event.set()

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    while not shutdown_event.is_set():
        try:
            success, failed = await process_pending_files(config, logger)
            if success or failed:
                logger.info("Cycle complete: %d success, %d failed", success, failed)
        except Exception as e:
            logger.exception("Error in daemon cycle: %s", e)

        try:
            await asyncio.wait_for(shutdown_event.wait(), timeout=poll_interval)
        except asyncio.TimeoutError:
            continue  # Normal poll cycle


# ─── Windows Task Scheduler Integration ───


def install_task() -> bool:
    """Install Windows Task Scheduler task for auto-start."""
    import subprocess

    task_name = "PersonalAIOSScreenTimeSync"
    script_path = SCRIPT_DIR / "screen_time_sync.py"
    python_exe = sys.executable

    # Create task XML
    xml_content = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Personal AI OS Screen Time Sync - uploads iPhone Screen Time reports</Description>
    <Author>{os.getenv('USERNAME', 'User')}</Author>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>true</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{python_exe}</Command>
      <Arguments>"{script_path}" --daemon</Arguments>
      <WorkingDirectory>{SCRIPT_DIR}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>"""

    xml_file = SCRIPT_DIR / "task.xml"
    with open(xml_file, "w", encoding="utf-16") as f:
        f.write(xml_content)

    try:
        # Delete existing task if any
        subprocess.run(["schtasks", "/Delete", "/TN", task_name, "/F"], capture_output=True)
        # Create new task
        result = subprocess.run(
            ["schtasks", "/Create", "/TN", task_name, "/XML", str(xml_file)],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            print(f"✅ Task '{task_name}' installed successfully")
            print("   Runs at user logon with --daemon flag")
            return True
        else:
            print(f"❌ Failed to install task: {result.stderr}")
            return False
    except Exception as e:
        print(f"❌ Error installing task: {e}")
        return False
    finally:
        if xml_file.exists():
            xml_file.unlink()


def uninstall_task() -> bool:
    """Uninstall Windows Task Scheduler task."""
    import subprocess

    task_name = "PersonalAIOSScreenTimeSync"

    try:
        result = subprocess.run(
            ["schtasks", "/Delete", "/TN", task_name, "/F"],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            print(f"✅ Task '{task_name}' uninstalled successfully")
            return True
        else:
            print(f"❌ Failed to uninstall task: {result.stderr}")
            return False
    except Exception as e:
        print(f"❌ Error uninstalling task: {e}")
        return False


def check_task_status() -> bool:
    """Check if the scheduled task exists and is enabled."""
    import subprocess

    task_name = "PersonalAIOSScreenTimeSync"

    try:
        result = subprocess.run(
            ["schtasks", "/Query", "/TN", task_name, "/V", "/FO", "CSV"],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            print(f"✅ Task '{task_name}' exists")
            print(result.stdout)
            return True
        else:
            print(f"ℹ️ Task '{task_name}' not found")
            return False
    except Exception as e:
        print(f"❌ Error checking task: {e}")
        return False


# ─── Main Entry Point ───


async def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(description="Personal AI OS Screen Time Sync")
    parser.add_argument("--daemon", action="store_true", help="Run continuously as daemon")
    parser.add_argument("--install", action="store_true", help="Install Windows Task Scheduler task")
    parser.add_argument("--uninstall", action="store_true", help="Uninstall Windows Task Scheduler task")
    parser.add_argument("--status", action="store_true", help="Check scheduled task status")
    parser.add_argument("--once", action="store_true", help="Run once and exit (default)")

    args = parser.parse_args()

    global config, logger
    config = load_config()
    logger = setup_logging(config["LOG_LEVEL"])

    logger.info("=== Screen Time Sync Started ===")
    logger.info("Config: API=%s, Pending=%s", config["API_BASE_URL"], config["PENDING_DIR"])

    if not validate_config(config, logger):
        return 1

    if args.install:
        return 0 if install_task() else 1

    if args.uninstall:
        return 0 if uninstall_task() else 1

    if args.status:
        check_task_status()
        return 0

    if args.daemon:
        await run_daemon(config, logger)
        logger.info("=== Screen Time Sync Stopped ===")
        return 0

    # Default: run once
    success, failed = await process_pending_files(config, logger)
    logger.info("=== Done: %d success, %d failed ===", success, failed)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))