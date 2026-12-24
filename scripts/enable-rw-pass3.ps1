<#
.SYNOPSIS
    Idempotent Pass 3 read-write transition script for music-curator on Windows (PowerShell 5.1 compatible).
.DESCRIPTION
    Backs up D:\Jellyserve\docker-compose.yml, flips music-curator mounts from :ro to :rw
    (preserving forward slashes), injects optional JELLYFIN_URL / JELLYFIN_API_KEY env references
    sourced from D:\Jellyserve\.env (without embedding secrets in docker-compose.yml), validates
    with docker compose config --quiet, rebuilds, recreates music-curator, and verifies health.
#>
[CmdletBinding()]
param(
    [string]$ComposeFile = "D:\Jellyserve\docker-compose.yml",
    [string]$EnvFile = "D:\Jellyserve\.env",
    [switch]$SkipRecreate
)

$ErrorActionPreference = "Stop"

function Write-Utf8NoBom {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Content
    )
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $utf8NoBom)
}

if (-not (Test-Path -LiteralPath $ComposeFile)) {
    throw "Compose file not found at $ComposeFile"
}

$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$backupFile = "$ComposeFile.bak-pass3-$timestamp"
Copy-Item -LiteralPath $ComposeFile -Destination $backupFile -Force
Write-Host "Backed up compose file to $backupFile"

# Inspect optional Jellyfin env vars in D:\Jellyserve\.env (never prints or copies secrets)
$hasJellyfinUrl = $false
$hasJellyfinKey = $false
if (Test-Path -LiteralPath $EnvFile) {
    $envLines = [System.IO.File]::ReadAllLines($EnvFile, [System.Text.Encoding]::UTF8)
    foreach ($envLine in $envLines) {
        if ($envLine -match "^\s*JELLYFIN_URL\s*=\s*\S+") {
            $hasJellyfinUrl = $true
        }
        if ($envLine -match "^\s*JELLYFIN_API_KEY\s*=\s*\S+") {
            $hasJellyfinKey = $true
        }
    }
    if ($hasJellyfinUrl -and $hasJellyfinKey) {
        Write-Host "Detected JELLYFIN_URL and JELLYFIN_API_KEY in $EnvFile."
    } else {
        Write-Host "Optional JELLYFIN_URL/JELLYFIN_API_KEY not fully set in $EnvFile; injecting empty-safe placeholders."
    }
} else {
    Write-Host "Env file $EnvFile not found; injecting empty-safe Jellyfin environment references."
}

$rawContent = [System.IO.File]::ReadAllText($ComposeFile, [System.Text.Encoding]::UTF8)
$newline = "`n"
if ($rawContent.Contains("`r`n")) {
    $newline = "`r`n"
}

$lines = [System.Text.RegularExpressions.Regex]::Split($rawContent, "\r?\n")
$serviceStart = -1
$serviceEnd = $lines.Length

for ($i = 0; $i -lt $lines.Length; $i++) {
    if ($lines[$i] -match "^\s{2}music-curator:\s*$") {
        $serviceStart = $i
        continue
    }
    if ($serviceStart -ge 0 -and $i -gt $serviceStart) {
        if ($lines[$i] -match "^(\S|\s{2}[A-Za-z0-9_-]+:\s*$)") {
            $serviceEnd = $i
            break
        }
    }
}

if ($serviceStart -lt 0) {
    throw "Could not locate 'music-curator:' service inside $ComposeFile. Run deploy-pass1.ps1 first."
}

$outLines = New-Object System.Collections.Generic.List[string]
for ($i = 0; $i -lt $serviceStart; $i++) {
    $outLines.Add($lines[$i])
}

# Extract music-curator service block and patch mounts + environment cleanly
$blockLines = New-Object System.Collections.Generic.List[string]
$hasEnvJellyfinUrl = $false
$hasEnvJellyfinKey = $false
$hasEnvRollbackArt = $false

for ($i = $serviceStart; $i -lt $serviceEnd; $i++) {
    $line = $lines[$i]

    # Flip :ro to :rw strictly for /music/jellyfin and /music/control4 mounts (preserving forward slashes)
    if ($line -match ":/music/(jellyfin|control4):ro(\s*)$") {
        $line = [System.Text.RegularExpressions.Regex]::Replace(
            $line,
            ":/music/(jellyfin|control4):ro(\s*)$",
            ":/music/`$1:rw`$2"
        )
    }

    if ($line -match "^\s{6}JELLYFIN_URL:") {
        $hasEnvJellyfinUrl = $true
    }
    if ($line -match "^\s{6}JELLYFIN_API_KEY:") {
        $hasEnvJellyfinKey = $true
    }
    if ($line -match "^\s{6}MUSIC_CURATOR_ROLLBACK_ART_DIR:") {
        $hasEnvRollbackArt = $true
    }

    $blockLines.Add($line)
}

# Inject Pass 3 environment variables under environment: if missing
$patchedBlock = New-Object System.Collections.Generic.List[string]
$injectedEnv = $false
for ($i = 0; $i -lt $blockLines.Count; $i++) {
    $line = $blockLines[$i]
    $patchedBlock.Add($line)

    if (-not $injectedEnv -and $line -match "^\s{4}environment:\s*$") {
        if (-not $hasEnvRollbackArt) {
            $patchedBlock.Add("      MUSIC_CURATOR_ROLLBACK_ART_DIR: /data/rollback_art")
        }
        if (-not $hasEnvJellyfinUrl) {
            $patchedBlock.Add('      JELLYFIN_URL: ${JELLYFIN_URL:-}')
        }
        if (-not $hasEnvJellyfinKey) {
            $patchedBlock.Add('      JELLYFIN_API_KEY: ${JELLYFIN_API_KEY:-}')
        }
        $injectedEnv = $true
    }
}

foreach ($bl in $patchedBlock) {
    $outLines.Add($bl)
}

for ($i = $serviceEnd; $i -lt $lines.Length; $i++) {
    $outLines.Add($lines[$i])
}

$updatedContent = [string]::Join($newline, $outLines)
Write-Utf8NoBom -Path $ComposeFile -Content $updatedContent
Write-Host "Updated music-curator mounts to :rw and registered Pass 3 environment variables."

Write-Host "Validating docker-compose.yml..."
& docker compose -f $ComposeFile config --quiet
if ($LASTEXITCODE -ne 0) {
    Copy-Item -LiteralPath $backupFile -Destination $ComposeFile -Force
    throw "docker compose config validation failed; restored backup from $backupFile"
}
Write-Host "Compose configuration validated successfully."

if ($SkipRecreate) {
    Write-Host "SkipRecreate specified; exiting before build/up."
    exit 0
}

Write-Host "Rebuilding music-curator image for Pass 3..."
& docker compose -f $ComposeFile build music-curator
if ($LASTEXITCODE -ne 0) {
    throw "docker compose build music-curator failed with exit code $LASTEXITCODE"
}

Write-Host "Recreating music-curator container with :rw mounts..."
& docker compose -f $ComposeFile up -d --no-deps --force-recreate music-curator
if ($LASTEXITCODE -ne 0) {
    throw "docker compose up music-curator failed with exit code $LASTEXITCODE"
}

Write-Host "Waiting for health check on http://127.0.0.1:3090/api/health..."
$healthy = $false
for ($attempt = 1; $attempt -le 20; $attempt++) {
    Start-Sleep -Seconds 2
    $status = & docker inspect --format "{{.State.Health.Status}}" music-curator 2>$null
    if ($status -eq "healthy") {
        $healthy = $true
        break
    }
}

if (-not $healthy) {
    throw "music-curator did not reach healthy status in time. Check 'docker logs music-curator'."
}

$healthJson = Invoke-RestMethod -Uri "http://127.0.0.1:3090/api/health" -Method Get
Write-Host ("music-curator is healthy (pass_stage={0}, mode={1})." -f $healthJson.pass_stage, $healthJson.mode)
