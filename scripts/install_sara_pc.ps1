<#
.SYNOPSIS
    Portable 1-Command Installer for SARA AGENT on another Windows PC (under 10 GB AI footprint).
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install_sara_pc.ps1 -InstallDir "C:\SARA"
    powershell -ExecutionPolicy Bypass -File .\install_sara_pc.ps1 -InstallDir "D:\SARA" -LightModel -BackupZip "E:\sara_backup_latest.zip"
#>
param(
    [string]$InstallDir = "D:\SARA",
    [string]$RepoUrl = "https://github.com/pinkmanx7/Sara.git",
    [string]$BackupZip = "",
    [switch]$LightModel
)

$ErrorActionPreference = "Stop"
Write-Host "=== SARA AGENT Portable Windows Installer (10 GB Lean Edition) ===" -ForegroundColor Cyan

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "Git is required. Install Git for Windows first (winget install Git.Git)."
}

$PyExe = (Get-Command python -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
if (-not $PyExe) {
    throw "Python 3.11+ is required. Install Python first (winget install Python.Python.3.12)."
}

if (-not (Test-Path $InstallDir)) {
    git clone --branch main $RepoUrl $InstallDir
} else {
    Push-Location $InstallDir
    git pull --ff-only origin main
    Pop-Location
}

Set-Location $InstallDir

$VenvDir = Join-Path $InstallDir ".venv"
if (-not (Test-Path $VenvDir)) {
    & $PyExe -m venv $VenvDir
}
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"

& $VenvPip install --upgrade pip
& $VenvPip install -r requirements.txt

New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir "data\backups") | Out-Null

if ($BackupZip -and (Test-Path $BackupZip)) {
    Write-Host "Restoring personal SARA backup from $BackupZip ..." -ForegroundColor Yellow
    Expand-Archive -Path $BackupZip -DestinationPath (Join-Path $InstallDir "data") -Force
}

if (Get-Command ollama -ErrorAction SilentlyContinue) {
    $ChatModel = if ($LightModel) { "qwen2.5:3b" } else { "qwen2.5:7b" }
    Write-Host "Pulling lean Ollama AI models ($ChatModel + nomic-embed-text)..." -ForegroundColor Cyan
    ollama pull $ChatModel
    ollama pull nomic-embed-text
} else {
    Write-Host "Ollama not found. Install Ollama (https://ollama.com) then run: ollama pull qwen2.5:7b ; ollama pull nomic-embed-text" -ForegroundColor Yellow
}

if (Test-Path ".\install_background_service.ps1") {
    powershell -ExecutionPolicy Bypass -File ".\install_background_service.ps1"
}

Write-Host "Installation complete! Launching SARA AGENT..." -ForegroundColor Green
$PyW = Join-Path $VenvDir "Scripts\pythonw.exe"
if (Test-Path $PyW) {
    Start-Process -FilePath $PyW -ArgumentList ".\scripts\sara_launcher.pyw" -WorkingDirectory $InstallDir
}
