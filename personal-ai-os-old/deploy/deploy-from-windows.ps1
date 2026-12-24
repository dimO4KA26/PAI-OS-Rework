# One-command deploy from Windows to a fresh Oracle Cloud Ubuntu VM.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File deploy\deploy-from-windows.ps1 `
#     -ServerIp 152.67.12.34 `
#     -KeyPath "C:\Users\you\Downloads\ssh-key.key" `
#     -Email "you@example.com"
#
# Domain is optional: by default it uses sslip.io, e.g. 152-67-12-34.sslip.io.
# The VM must already exist, have ports 80/443 open in the VCN, and allow SSH.

param(
    [Parameter(Mandatory = $true)][string]$ServerIp,
    [Parameter(Mandatory = $true)][string]$KeyPath,
    [string]$Domain = "",
    [string]$Email = ""
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) { throw "OpenSSH client not found (ssh)." }
if (-not (Get-Command scp -ErrorAction SilentlyContinue)) { throw "OpenSSH client not found (scp)." }
if (-not (Test-Path $KeyPath)) { throw "SSH key not found: $KeyPath" }

$root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $root ".env"
if (-not (Test-Path $envFile)) { throw "Local .env not found: $envFile" }

if ([string]::IsNullOrWhiteSpace($Domain)) {
    if ($ServerIp -notmatch '^\d{1,3}(\.\d{1,3}){3}$') {
        throw "ServerIp must be an IPv4 address when Domain is omitted."
    }
    $Domain = ($ServerIp -replace '\.', '-') + '.sslip.io'
}

$archive = Join-Path $PSScriptRoot "personal-ai-os-deploy.tar.gz"
$remote = "ubuntu@$ServerIp"
$sshArgs = @("-i", $KeyPath, "-o", "StrictHostKeyChecking=accept-new")

function Invoke-Remote([string]$Command) {
    & ssh @sshArgs $remote $Command
    if ($LASTEXITCODE -ne 0) { throw "Remote command failed: $Command" }
}

Write-Host "==> Building archive"
& (Join-Path $PSScriptRoot "make-archive.ps1")
if ($LASTEXITCODE -ne 0) { throw "Archive build failed." }

Write-Host "==> Preparing /opt/personal-ai-os on $ServerIp"
Invoke-Remote "sudo mkdir -p /opt/personal-ai-os && sudo chown ubuntu:ubuntu /opt/personal-ai-os"

Write-Host "==> Uploading archive and .env"
& scp @sshArgs $archive "${remote}:/tmp/personal-ai-os-deploy.tar.gz"
if ($LASTEXITCODE -ne 0) { throw "Archive upload failed." }
& scp @sshArgs $envFile "${remote}:/tmp/personal-ai-os.env"
if ($LASTEXITCODE -ne 0) { throw ".env upload failed." }

Write-Host "==> Extracting project"
$extract = "cd /opt/personal-ai-os && tar -xzf /tmp/personal-ai-os-deploy.tar.gz && mv /tmp/personal-ai-os.env .env && chmod 600 .env"
Invoke-Remote $extract

Write-Host "==> Running installer for $Domain"
Invoke-Remote "cd /opt/personal-ai-os && sudo bash deploy/install.sh '$Domain' '$Email'"

Write-Host "==> Checking HTTPS endpoint"
try {
    $health = Invoke-WebRequest -Uri "https://$Domain/health" -UseBasicParsing -TimeoutSec 20
    Write-Host "Health: $($health.Content)"
}
catch {
    Write-Warning "HTTPS check failed: $($_.Exception.Message)"
    Write-Host "Try: ssh -i `"$KeyPath`" $remote `"curl -fsS http://127.0.0.1:8000/health; journalctl -u personal-ai-os -n 50 --no-pager`""
}

Write-Host ""
Write-Host "Deployed: https://$Domain"
Write-Host "Logs:     ssh -i `"$KeyPath`" $remote `"journalctl -u personal-ai-os -f`""
