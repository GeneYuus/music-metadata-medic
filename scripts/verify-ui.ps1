<#
.SYNOPSIS
    Pass 5 final QA, production frontend build, Docker rebuild, and health verification script for music-curator.
.DESCRIPTION
    Runs a clean production frontend build (npm run build), rebuilds and recreates the
    music-curator service from D:\Jellyserve\docker-compose.yml without touching sibling
    containers, and asserts Status=running, Restarts=0, Health=healthy, and HTTP 200 OK
    from /api/health. Compatible with Windows PowerShell 5.1+.
#>
[CmdletBinding()]
param(
    [string]$ProjectRoot = "D:\Jellyserve\music-curator\src",
    [string]$ComposeFile = "D:\Jellyserve\docker-compose.yml",
    [string]$ContainerName = "music-curator",
    [string]$HealthUrl = "http://127.0.0.1:3090/api/health",
    [int]$HealthTimeoutSeconds = 60,
    [switch]$SkipFrontendBuild
)

$ErrorActionPreference = "Stop"

if (-not $SkipFrontendBuild) {
    if (-not (Test-Path -LiteralPath $ProjectRoot)) {
        throw "Project root not found at $ProjectRoot"
    }
    Write-Host "Running clean production frontend build in $ProjectRoot..."
    Push-Location -LiteralPath $ProjectRoot
    try {
        & npm run lint
        if ($LASTEXITCODE -ne 0) {
            throw "TypeScript lint check failed with exit code $LASTEXITCODE"
        }
        & npm run build
        if ($LASTEXITCODE -ne 0) {
            throw "Production frontend build failed with exit code $LASTEXITCODE"
        }
    }
    finally {
        Pop-Location
    }
    Write-Host "Frontend build completed cleanly."
}

if (-not (Test-Path -LiteralPath $ComposeFile)) {
    throw "Compose file not found at $ComposeFile"
}

Write-Host "Rebuilding and recreating $ContainerName via $ComposeFile..."
& docker compose -f $ComposeFile up -d --build --no-deps --force-recreate $ContainerName
if ($LASTEXITCODE -ne 0) {
    throw "docker compose up failed with exit code $LASTEXITCODE"
}

Write-Host "Waiting up to $HealthTimeoutSeconds seconds for $ContainerName to report running and healthy..."
$deadline = (Get-Date).AddSeconds($HealthTimeoutSeconds)
$status = ""
$restarts = ""
$health = ""

while ((Get-Date) -lt $deadline) {
    $status = (& docker inspect --format "{{.State.Status}}" $ContainerName 2>$null)
    $restarts = (& docker inspect --format "{{.RestartCount}}" $ContainerName 2>$null)
    $health = (& docker inspect --format "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}" $ContainerName 2>$null)

    if ($status -eq "running" -and $health -eq "healthy") {
        break
    }
    Start-Sleep -Seconds 2
}

Write-Host ("Container inspection -> Status={0}, Restarts={1}, Health={2}" -f $status, $restarts, $health)

if ($status -ne "running") {
    throw "Expected Status=running, got '$status'."
}
if ($restarts -ne "0") {
    throw "Expected Restarts=0, got '$restarts'."
}
if ($health -ne "healthy") {
    throw "Expected Health=healthy, got '$health'. Run 'docker logs $ContainerName' to inspect."
}

Write-Host "Checking $HealthUrl..."
$response = Invoke-WebRequest -Uri $HealthUrl -Method Get -UseBasicParsing -TimeoutSec 10
if ($response.StatusCode -ne 200) {
    throw "Expected HTTP 200 OK from $HealthUrl, got $($response.StatusCode)."
}

Write-Host ("PASS: Status={0}, Restarts={1}, Health={2}, /api/health={3} OK" -f $status, $restarts, $health, $response.StatusCode)
Write-Host ("Health payload: {0}" -f $response.Content)
