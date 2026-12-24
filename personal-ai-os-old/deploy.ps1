#!/usr/bin/env powershell
<#
.SYNOPSIS
    Deploy Personal AI OS to Oracle Cloud ARM64
.DESCRIPTION
    Builds Docker image, pushes to registry, deploys via SSH
#>

param(
    [string]$Host = "89.168.122.242",
    [string]$User = "ubuntu",
    [string]$KeyPath = "$env:USERPROFILE\.ssh\oracle_key",
    [string]$ImageTag = "personal-ai-os:latest",
    [string]$Registry = ""
)

$ErrorActionPreference = "Stop"

Write-Host "=== Personal AI OS Deploy ===" -ForegroundColor Cyan
Write-Host "Target: $User@$Host" -ForegroundColor Gray

# 1. Build Docker image
Write-Host "`n[1/5] Building Docker image..." -ForegroundColor Yellow
docker build -t $ImageTag .
if ($LASTEXITCODE -ne 0) { throw "Docker build failed" }

# 2. Save image to tar (for transfer)
Write-Host "`n[2/5] Saving image to tar..." -ForegroundColor Yellow
$TarPath = "personal-ai-os.tar"
docker save $ImageTag -o $TarPath
if ($LASTEXITCODE -ne 0) { throw "Docker save failed" }

# 3. Copy to server
Write-Host "`n[3/5] Copying to server..." -ForegroundColor Yellow
scp -i $KeyPath $TarPath $User@$Host:/tmp/
if ($LASTEXITCODE -ne 0) { throw "SCP failed" }

# 4. Deploy on server
Write-Host "`n[4/5] Deploying on server..." -ForegroundColor Yellow
$DeployScript = @"
set -e
cd /opt/personal-ai-os 2>/dev/null || mkdir -p /opt/personal-ai-os && cd /opt/personal-ai-os

# Load image
docker load -i /tmp/personal-ai-os.tar

# Stop old container
docker stop personal-ai-os 2>/dev/null || true
docker rm personal-ai-os 2>/dev/null || true

# Run new container
docker run -d \
  --name personal-ai-os \
  --restart unless-stopped \
  -p 8000:8000 \
  -v /opt/personal-ai-os/data:/app/data \
  -v /opt/personal-ai-os/.env:/app/.env:ro \
  --env-file /opt/personal-ai-os/.env \
  personal-ai-os:latest

# Cleanup
rm /tmp/personal-ai-os.tar
docker image prune -f

echo "Deploy complete"
"@

ssh -i $KeyPath $User@$Host "$DeployScript"
if ($LASTEXITCODE -ne 0) { throw "Remote deploy failed" }

# 5. Verify
Write-Host "`n[5/5] Verifying deployment..." -ForegroundColor Yellow
Start-Sleep -Seconds 5

$HealthUrl = "https://$Host/api/meta"
$AppUrl = "https://$Host/app/"

try {
    $Health = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 10
    Write-Host "Health check: OK" -ForegroundColor Green
    Write-Host "  Version: $($Health.version)" -ForegroundColor Gray
    Write-Host "  DB: $($Health.database_connected)" -ForegroundColor Gray
}
catch {
    Write-Host "Health check FAILED: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

try {
    $App = Invoke-WebRequest -Uri $AppUrl -TimeoutSec 10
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
Write-Host "App: https://$Host/app/" -ForegroundColor Gray
Write-Host "API: https://$Host/api/meta" -ForegroundColor Gray