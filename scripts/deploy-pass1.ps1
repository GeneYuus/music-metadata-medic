<#
.SYNOPSIS
    Idempotent Pass 1 deployment script for music-curator on Windows (PowerShell 5.1 compatible).
.DESCRIPTION
    Backs up D:\Jellyserve\docker-compose.yml, injects the strictly read-only music-curator
    service and music_curator_data named volume (writing UTF-8 without BOM), validates with
    docker compose config --quiet, builds, and starts only music-curator.
#>
[CmdletBinding()]
param(
    [string]$ComposeFile = "D:\Jellyserve\docker-compose.yml",
    [string]$JellyfinHostPath = "D:/Jellymedia/Music",
    [string]$Control4HostPath = "D:/Control4/Music-FLAC",
    [switch]$SkipStart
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
$backupFile = "$ComposeFile.bak-$timestamp"
Copy-Item -LiteralPath $ComposeFile -Destination $backupFile -Force
Write-Host "Backed up compose file to $backupFile"

$rawContent = [System.IO.File]::ReadAllText($ComposeFile, [System.Text.Encoding]::UTF8)
$newline = "`n"
if ($rawContent.Contains("`r`n")) {
    $newline = "`r`n"
}

# Build read-only volume lines using forward slashes
$volumeLines = New-Object System.Collections.Generic.List[string]
$volumeLines.Add("      - music_curator_data:/data")
$volumeLines.Add("      - ${JellyfinHostPath}:/music/jellyfin:ro")

$control4WinPath = $Control4HostPath.Replace("/", "\")
if (Test-Path -LiteralPath $control4WinPath) {
    $volumeLines.Add("      - ${Control4HostPath}:/music/control4:ro")
    Write-Host "Detected Control4 music library at $control4WinPath (mounting :ro)."
} else {
    Write-Host "Control4 path $control4WinPath not found; skipping optional /music/control4 mount."
}

$volumesBlock = [string]::Join($newline, $volumeLines)

$serviceSnippet = @(
    "  music-curator:"
    "    build:"
    "      context: ./music-curator/src"
    "      dockerfile: Dockerfile"
    "    container_name: music-curator"
    "    restart: unless-stopped"
    "    ports:"
    "      - `"3090:3090`""
    "    environment:"
    "      TZ: America/New_York"
    "      MUSIC_CURATOR_DB_PATH: /data/music_curator.db"
    "      MUSIC_CURATOR_ROOTS: jellyfin=/music/jellyfin,control4=/music/control4"
    "    volumes:"
    $volumesBlock
    "    labels:"
    "      dev.quenary.tugtainer.protected: `"true`""
    "    healthcheck:"
    "      test: [`"CMD-SHELL`", `"curl -fsS http://127.0.0.1:3090/api/health || exit 1`"]"
    "      interval: 30s"
    "      timeout: 5s"
    "      retries: 3"
    "      start_period: 15s"
) -join $newline

$updatedContent = $rawContent

if ($updatedContent -notmatch "(?m)^\s{2}music-curator:\s*$") {
    $lines = [System.Text.RegularExpressions.Regex]::Split($updatedContent, "\r?\n")
    $outLines = New-Object System.Collections.Generic.List[string]
    $inServices = $false
    $insertedService = $false

    for ($i = 0; $i -lt $lines.Length; $i++) {
        $line = $lines[$i]
        if ($line -match "^services:\s*$") {
            $inServices = $true
            $outLines.Add($line)
            continue
        }
        if ($inServices -and -not $insertedService -and $line -match "^[A-Za-z0-9_-]+:\s*") {
            $outLines.Add("")
            $outLines.Add($serviceSnippet)
            $outLines.Add("")
            $insertedService = $true
            $inServices = $false
        }
        $outLines.Add($line)
    }

    if (-not $insertedService) {
        if (-not $inServices) {
            throw "Could not locate top-level 'services:' section in $ComposeFile"
        }
        $outLines.Add("")
        $outLines.Add($serviceSnippet)
    }

    $updatedContent = [string]::Join($newline, $outLines)
    Write-Host "Injected music-curator service definition."
} else {
    Write-Host "music-curator service already exists in $ComposeFile; leaving service block intact."
}

if ($updatedContent -notmatch "(?m)^\s{2}music_curator_data:\s*$") {
    if ($updatedContent -match "(?m)^volumes:\s*$") {
        $updatedContent = [System.Text.RegularExpressions.Regex]::Replace(
            $updatedContent,
            "(?m)^volumes:\s*$",
            ("volumes:" + $newline + "  music_curator_data:"),
            1
        )
    } else {
        $updatedContent = $updatedContent.TrimEnd() + $newline + $newline + "volumes:" + $newline + "  music_curator_data:" + $newline
    }
    Write-Host "Registered named volume music_curator_data."
}

Write-Utf8NoBom -Path $ComposeFile -Content $updatedContent

Write-Host "Validating docker-compose.yml..."
& docker compose -f $ComposeFile config --quiet
if ($LASTEXITCODE -ne 0) {
    Copy-Item -LiteralPath $backupFile -Destination $ComposeFile -Force
    throw "docker compose config validation failed; restored backup from $backupFile"
}
Write-Host "Compose configuration validated successfully."

if ($SkipStart) {
    Write-Host "SkipStart specified; exiting before build/up."
    exit 0
}

Write-Host "Building music-curator image..."
& docker compose -f $ComposeFile build music-curator
if ($LASTEXITCODE -ne 0) {
    throw "docker compose build music-curator failed with exit code $LASTEXITCODE"
}

Write-Host "Starting music-curator container..."
& docker compose -f $ComposeFile up -d --no-deps music-curator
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

Write-Host "music-curator is running and healthy at http://localhost:3090 (Pass 1 strictly read-only)."
