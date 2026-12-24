<#
.SYNOPSIS
    One-command health check for the Personal AI OS Oracle deployment.

.DESCRIPTION
    Verifies the public HTTPS endpoint, the systemd service, local health,
    recent error logs, database/reminder stats, backups, disk and memory.

.PARAMETER Server
    SSH host (default: 89.168.122.242).

.PARAMETER User
    SSH user (default: ubuntu).

.PARAMETER KeyPath
    Path to the SSH private key (default: ~/.ssh/personal-ai-os.key).

.PARAMETER Domain
    Public HTTPS domain (default: 89-168-122-242.sslip.io).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File deploy\verify-server.ps1
#>
param(
    [string]$Server = "89.168.122.242",
    [string]$User = "ubuntu",
    [string]$KeyPath = "$env:USERPROFILE\.ssh\personal-ai-os.key",
    [string]$Domain = "89-168-122-242.sslip.io",
    [int]$ErrorLogMinutes = 10
)

$ErrorActionPreference = "Continue"
$script:failed = $false

function Write-Section([string]$title) {
    Write-Host ""
    Write-Host "=== $title ===" -ForegroundColor Cyan
}

function Fail([string]$message) {
    Write-Host "FAIL: $message" -ForegroundColor Red
    $script:failed = $true
}

if (-not (Test-Path -LiteralPath $KeyPath)) {
    Fail "SSH key not found: $KeyPath"
    exit 1
}

$sshArgs = @("-i", $KeyPath, "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "$User@$Server")

# 1. Public HTTPS health
Write-Section "Public HTTPS"
try {
    $resp = Invoke-WebRequest -Uri "https://$Domain/health" -UseBasicParsing -TimeoutSec 20
    Write-Host "HTTP $($resp.StatusCode): $($resp.Content)"
    if ($resp.StatusCode -ne 200) { Fail "HTTPS health returned $($resp.StatusCode)" }
    try {
        $json = $resp.Content | ConvertFrom-Json
        if ($json.status -ne "ok") { Fail "status=$($json.status)" }
        if ($json.database -ne "connected") { Fail "database=$($json.database)" }
        if ($json.scheduler -ne "running") { Fail "scheduler=$($json.scheduler)" }
    } catch {
        Fail "HTTPS health body is not valid JSON: $($_.Exception.Message)"
    }
} catch {
    Fail "HTTPS health request failed: $($_.Exception.Message)"
}

# 2. Remote checks (single SSH session)
Write-Section "Remote checks"
$remoteScript = @'
set -u
cd /opt/personal-ai-os 2>/dev/null || { echo "APP_DIR_MISSING"; exit 2; }

echo "-- service --"
systemctl is-active personal-ai-os
systemctl is-enabled personal-ai-os 2>/dev/null || true

echo "-- local health --"
curl -fsS --max-time 8 http://127.0.0.1:8000/health || echo "LOCAL_HEALTH_FAILED"
echo

echo "-- database --"
.venv/bin/python - <<'PY'
import os, sqlite3
c = sqlite3.connect("data/personal_ai_os.db")
tasks = c.execute("select count(*) from tasks where deleted_at is null").fetchone()[0]
open_tasks = c.execute("select count(*) from tasks where deleted_at is null and status not in ('done','cancelled')").fetchone()[0]
entries = c.execute("select count(*) from entries where deleted_at is null").fetchone()[0]
pending_rem = c.execute("select count(*) from reminders where status='pending'").fetchone()[0]
print(f"tasks: {tasks} (open: {open_tasks}) | entries: {entries} | pending reminders: {pending_rem}")
backup_dir = "data/backups"
if os.path.isdir(backup_dir):
    files = sorted(os.listdir(backup_dir))
    print("backups:", len(files), "| newest:", files[-1] if files else "none")
else:
    print("backups: directory missing")
PY

echo "-- resources --"
df -h / | tail -1
free -m | head -2 | tail -1

echo "-- recent errors --"
sudo journalctl -u personal-ai-os --since "-__MINUTES__ minutes ago" --no-pager 2>/dev/null \
  | grep -iE "error|traceback|conflict|exception" | grep -v "GET /health" | tail -8 || echo "no recent errors"
'@
$remoteScript = $remoteScript.Replace("__MINUTES__", "$ErrorLogMinutes")

$remoteOutput = $remoteScript | & ssh @sshArgs "bash -s" 2>&1
$remoteExit = $LASTEXITCODE
$remoteText = ($remoteOutput | Out-String).Trim()
Write-Host $remoteText

if ($remoteExit -ne 0) { Fail "remote check exited with code $remoteExit" }
if ($remoteText -match "LOCAL_HEALTH_FAILED") { Fail "local /health did not respond" }
if ($remoteText -match "APP_DIR_MISSING") { Fail "app directory /opt/personal-ai-os missing" }

# Parse service state line after "-- service --"
if ($remoteText -match "(?m)^-- service --\r?\n(active)\r?$") {
    Write-Host "Service is active." -ForegroundColor Green
} else {
    Fail "personal-ai-os service is not active"
}

$errorLines = @()
$inErrors = $false
foreach ($line in ($remoteText -split "`r?`n")) {
    if ($line -eq "-- recent errors --") { $inErrors = $true; continue }
    if ($inErrors -and $line.Trim() -and $line -notmatch "^no recent errors$") { $errorLines += $line }
}
if ($errorLines.Count -gt 0) {
    Write-Host "WARN: recent error lines found in journal (see above)." -ForegroundColor Yellow
}

# 3. Summary
Write-Section "Result"
if ($script:failed) {
    Write-Host "VERIFY FAILED" -ForegroundColor Red
    exit 1
} else {
    Write-Host "ALL CHECKS PASSED" -ForegroundColor Green
    exit 0
}
