# Builds deploy/personal-ai-os-deploy.tar.gz without secrets, virtualenv or runtime data.
# Upload the archive to the server with scp, then extract it to /opt/personal-ai-os.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$stage = Join-Path $env:TEMP "personal-ai-os-deploy"
$out = Join-Path $PSScriptRoot "personal-ai-os-deploy.tar.gz"

if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Path $stage | Out-Null

$excludeDirs = @(".venv", "data", ".git", ".pytest_cache", ".ruff_cache", "personal_ai_os.egg-info", "__pycache__")
$excludeFiles = @(".env", "app.zip", "*.pyc")

# robocopy exit codes 0-7 mean success.
$roboArgs = @($root, $stage, "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP")
$roboArgs += "/XD"
$roboArgs += $excludeDirs
$roboArgs += "/XF"
$roboArgs += $excludeFiles
& robocopy @roboArgs | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed with exit code $LASTEXITCODE" }

if (Test-Path $out) { Remove-Item $out -Force }
# Windows tar writes forward-slash paths, which Linux extracts correctly.
& tar -czf $out -C $stage .
if ($LASTEXITCODE -ne 0) { throw "tar failed with exit code $LASTEXITCODE" }

Remove-Item $stage -Recurse -Force
Write-Host "Created: $out"
Write-Host "Upload:  scp `"$out`" ubuntu@<SERVER_IP>:/tmp/personal-ai-os-deploy.tar.gz"
