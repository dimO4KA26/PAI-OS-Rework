#!/usr/bin/env powershell
<#
.SYNOPSIS
    Deploy Personal AI OS to Oracle Cloud ARM64 (builds on remote server)
#>

param(
    [string]$TargetHost = "89.168.122.242",
    [string]$TargetUser = "ubuntu",
    [string]$KeyPath = "D:\Profiles\Downloads\ssh-key-2026-12-18(3).key",
    [string]$RemoteDir = "/opt/personal-ai-os"
)

$ErrorActionPreference = "Stop"

$SshTarget = '{0}@{1}' -f $TargetUser, $TargetHost

Write-Host "=== Personal AI OS Remote Deploy ===" -ForegroundColor Cyan
Write-Host "Target: $SshTarget" -ForegroundColor Gray
Write-Host "Key: $KeyPath" -ForegroundColor Gray

# 1. Create deployment package (exclude heavy dirs)
Write-Host "`n[1/6] Creating deployment package..." -ForegroundColor Yellow
$TarPath = "deploy-package.tar.gz"
& tar -czf $TarPath --exclude=".git" --exclude=".venv" --exclude="__pycache__" --exclude=".pytest_cache" --exclude=".ruff_cache" --exclude="data" --exclude="deploy" --exclude="docs" --exclude="tests" --exclude="*.pyc" --exclude="*.pyo" --exclude="*.tar" --exclude="*.tar.gz" --exclude="personal_ai_os.egg-info" --exclude="*.log" --exclude=".DS_Store" --exclude="*.key" .
if ($LASTEXITCODE -ne 0) { throw "Tar creation failed" }
Write-Host "Package size: $([math]::Round((Get-Item $TarPath).Length/1MB, 1)) MB" -ForegroundColor Gray

# 2. Copy to server
Write-Host "`n[2/6] Copying to server..." -ForegroundColor Yellow
$RemoteTarget = '{0}@{1}:/tmp/' -f $TargetUser, $TargetHost
$ScpArgs = @("-i", $KeyPath, "-o", "StrictHostKeyChecking=no", $TarPath, $RemoteTarget)
& scp @ScpArgs
if ($LASTEXITCODE -ne 0) { throw "SCP failed" }

# 3. Prepare server (install Docker if needed, create dirs)
Write-Host "`n[3/6] Preparing server..." -ForegroundColor Yellow
$PrepScript = @"
set -e
# Install Docker if not present
if ! command -v docker &> /dev/null; then
    echo "Installing Docker..."
    curl -fsSL https://get.docker.com | sh
    sudo usermod -aG docker ubuntu
    newgrp docker << 'EOF'
EOF
fi

# Create project directory
mkdir -p $RemoteDir
cd $RemoteDir

# Extract new code
tar -xzf /tmp/deploy-package.tar.gz
rm /tmp/deploy-package.tar.gz

# Create data dirs
mkdir -p data/tmp data/backups data/captures

echo "Server prep complete"
"@
$SshArgs = @("-i", $KeyPath, "-o", "StrictHostKeyChecking=no", $SshTarget, $PrepScript)
& ssh @SshArgs
if ($LASTEXITCODE -ne 0) { throw "Server prep failed" }

# 4. Build Docker image on server (ARM64 native)
Write-Host "`n[4/6] Building Docker image on server (ARM64)..." -ForegroundColor Yellow
$BuildScript = @"
set -e
cd $RemoteDir
docker build -t personal-ai-os:latest .
echo "Build complete"
"@
$SshArgs = @("-i", $KeyPath, "-o", "StrictHostKeyChecking=no", $SshTarget, $BuildScript)
& ssh @SshArgs
if ($LASTEXITCODE -ne 0) { throw "Docker build failed" }

# 5. Deploy container
Write-Host "`n[5/6] Deploying container..." -ForegroundColor Yellow
$DeployScript = @"
set -e
cd $RemoteDir

# Stop old - force kill if needed
docker kill personal-ai-os 2>/dev/null || true
docker rm personal-ai-os 2>/dev/null || true
sleep 3

# Run new (HOST=0.0.0.0 for Docker)
docker run -d \
  --name personal-ai-os \
  --restart unless-stopped \
  -p 8000:8000 \
  -v $RemoteDir/data:/app/data \
  -v $RemoteDir/.env:/app/.env:ro \
  --env-file $RemoteDir/.env \
  -e HOST=0.0.0.0 \
  personal-ai-os:latest

# Cleanup old images
docker image prune -f

echo "Container deployed"
"@
$SshArgs = @("-i", $KeyPath, "-o", "StrictHostKeyChecking=no", $SshTarget, $DeployScript)
& ssh @SshArgs
if ($LASTEXITCODE -ne 0) { throw "Container deploy failed" }

# 6. Verify (via HTTP on port 8000 - nginx/SSL not yet configured)
Write-Host "`n[6/6] Verifying deployment..." -ForegroundColor Yellow
Write-Host "DEBUG: TargetHost = '$TargetHost'" -ForegroundColor Gray
Start-Sleep -Seconds 10

$HealthUrl = "http://${TargetHost}:8000/api/meta"
$AppUrl = "http://${TargetHost}:8000/app/"
Write-Host "DEBUG: HealthUrl = '$HealthUrl'" -ForegroundColor Gray

try {
    $Health = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 15
    Write-Host "Health check: OK" -ForegroundColor Green
    Write-Host "  Version: $($Health.version)" -ForegroundColor Gray
    Write-Host "  DB: $($Health.database_connected)" -ForegroundColor Gray
    Write-Host "  Schema: $($Health.schema_version)" -ForegroundColor Gray
}
catch {
    Write-Host "Health check FAILED: $($_.Exception.Message)" -ForegroundColor Red
    # Show logs for debugging
    $SshArgs = @("-i", $KeyPath, "-o", "StrictHostKeyChecking=no", $SshTarget, "docker logs personal-ai-os --tail 50")
    & ssh @SshArgs
    exit 1
}

try {
    $App = Invoke-WebRequest -Uri $AppUrl -TimeoutSec 15
    if ($App.StatusCode -eq 200) {
        Write-Host "Mini App: OK (200)" -ForegroundColor Green
    } else {
        Write-Host "Mini App: HTTP $($App.StatusCode)" -ForegroundColor Yellow
    }
}
catch {
    Write-Host "Mini App check FAILED: $($_.Exception.Message)" -ForegroundColor Red
}

Write-Host "`n=== Deploy Complete ===" -ForegroundColor Cyan
Write-Host "App: http://$TargetHost:8000/app/" -ForegroundColor Gray
Write-Host "API: http://$TargetHost:8000/api/meta" -ForegroundColor Gray
Write-Host "`nNote: nginx + SSL setup needed for production HTTPS access" -ForegroundColor Yellow

# Cleanup local tar
Remove-Item $TarPath -Force -ErrorAction SilentlyContinue