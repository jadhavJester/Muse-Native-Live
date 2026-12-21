<#
.SYNOPSIS
    One-command Windows installer for Muse-Native-Live (Jarvis).
    Usage:
      irm https://raw.githubusercontent.com/jadhavJester/Muse-Native-Live/main/install.ps1 | iex
#>
$ErrorActionPreference = "Stop"
$RepoUrl = "https://github.com/jadhavJester/Muse-Native-Live.git"
$InstallRoot = Join-Path $env:USERPROFILE ".jarvis\app"

Write-Host "==============================================" -ForegroundColor Magenta
Write-Host "   Installing Jarvis (Muse-Native-Live)       " -ForegroundColor Magenta
Write-Host "==============================================" -ForegroundColor Magenta

# 1. Ensure Python 3.10+ is available (auto-install via winget if missing)
$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCmd) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "Python 3.10+ is required. Please install Python 3.12 from https://python.org and re-run."
    }
    Write-Host "Python not found — installing Python 3.12 via winget..." -ForegroundColor Yellow
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
}

# 2. Ensure Git is available (or download zip if missing)
$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if (-not $gitCmd) {
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Host "Git not found — installing Git via winget..." -ForegroundColor Yellow
        winget install -e --id Git.Git --accept-package-agreements --accept-source-agreements
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
    }
}

# 3. Clone or update repository
if (Test-Path (Join-Path $InstallRoot ".git")) {
    Write-Host "Updating existing installation at $InstallRoot..." -ForegroundColor Cyan
    git -C $InstallRoot pull --ff-only
} else {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $InstallRoot) | Out-Null
    Write-Host "Cloning repository to $InstallRoot..." -ForegroundColor Cyan
    git clone $RepoUrl $InstallRoot
}

# 4. Create venv & install package
$VenvPython = Join-Path $InstallRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating Python virtual environment..." -ForegroundColor Cyan
    python -m venv (Join-Path $InstallRoot ".venv")
}

Write-Host "Installing dependencies..." -ForegroundColor Cyan
& $VenvPython -m pip install --upgrade pip
& $VenvPython -m pip install -e $InstallRoot

# 4b. Add venv Scripts folder to User PATH so `jarvis` works in any terminal
$VenvScripts = Join-Path $InstallRoot ".venv\Scripts"
$userPath = [System.Environment]::GetEnvironmentVariable("Path", "User")
if (-not $userPath) { $userPath = "" }
if ($userPath.Split(";") -notcontains $VenvScripts) {
    $newPath = if ($userPath) { "$userPath;$VenvScripts" } else { $VenvScripts }
    [System.Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    $env:Path = "$env:Path;$VenvScripts"
    Write-Host "Added $VenvScripts to your User PATH." -ForegroundColor Green
}

# 5. Launch interactive CLI setup wizard
Write-Host ""
Write-Host "Launching interactive setup wizard..." -ForegroundColor Green
& $VenvPython (Join-Path $InstallRoot "main.py") --setup
