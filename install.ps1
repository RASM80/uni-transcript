<#
.SYNOPSIS
    Uni-Transcript Studio — Single-Run Windows PowerShell Installer
.EXAMPLE
    .\install.ps1
    .\install.ps1 -Whisper -Start
    irm https://raw.githubusercontent.com/RASM80/uni-transcript/main/install.ps1 | iex
#>
param(
    [switch]$Whisper,
    [switch]$Start,
    [switch]$NoStart,
    [switch]$Yes,
    [string]$Dir = "uni-transcript"
)

$ErrorActionPreference = "Stop"
$RepoUrl = "https://github.com/RASM80/uni-transcript.git"

function Write-Info($msg) { Write-Host "[INFO] $msg" -ForegroundColor Cyan }
function Write-Ok($msg)   { Write-Host "[OK]   $msg" -ForegroundColor Green }
function Write-Warn($msg) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }
function Write-Err($msg)  { Write-Host "[ERR]  $msg" -ForegroundColor Red }

Write-Host ""
Write-Host "=========================================================="
Write-Host "  Uni-Transcript Studio — Automated Setup (Windows)"
Write-Host "=========================================================="
Write-Host ""

# 1. Ensure we are inside the repository (clone if run standalone)
if (-not (Test-Path "requirements.txt") -or -not (Test-Path "run_dashboard.py")) {
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Err "Git is required to clone the repository. Install via: winget install Git.Git"
        exit 1
    }
    if (Test-Path (Join-Path $Dir ".git")) {
        Write-Info "Repository already exists in '$Dir'. Entering directory..."
        Set-Location $Dir
    } else {
        Write-Info "Cloning Uni-Transcript Studio into '$Dir'..."
        git clone $RepoUrl $Dir
        Set-Location $Dir
    }
}
Write-Ok "Project directory: $(Get-Location)"

# 2. Locate Python 3.10+
$PyCmd = $null
$PyArgs = @()
foreach ($candidate in @(@("python"), @("python3"), @("py", "-3"))) {
    $exe = $candidate[0]
    $extra = if ($candidate.Length -gt 1) { $candidate[1..($candidate.Length - 1)] } else { @() }
    if (Get-Command $exe -ErrorAction SilentlyContinue) {
        try {
            & $exe @extra -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) {
                $PyCmd = $exe
                $PyArgs = $extra
                break
            }
        } catch {}
    }
}

if (-not $PyCmd) {
    Write-Err "Python 3.10 or newer is required."
    Write-Host "  Install via PowerShell: winget install -e --id Python.Python.3.12"
    exit 1
}

$PyVer = & $PyCmd @PyArgs -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
Write-Ok "Found Python $PyVer ($PyCmd $($PyArgs -join ' '))"

# 3. Check FFmpeg & FFprobe
$HasFfmpeg = (Get-Command ffmpeg -ErrorAction SilentlyContinue) -and (Get-Command ffprobe -ErrorAction SilentlyContinue)
if ($HasFfmpeg) {
    Write-Ok "Found FFmpeg & FFprobe"
} else {
    Write-Warn "FFmpeg / FFprobe not found on PATH (required for audio filtering and chunking)."
    if ((Get-Command winget -ErrorAction SilentlyContinue) -and (-not $Yes)) {
        $ans = Read-Host "Install FFmpeg automatically with winget? [Y/n]"
        if ([string]::IsNullOrWhiteSpace($ans) -or $ans -match "^[Yy]") {
            winget install -e --id Gyan.FFmpeg
        }
    } else {
        Write-Host "  Install later via PowerShell: winget install Gyan.FFmpeg"
    }
}

# 4. Create virtual environment (env/)
if (-not (Test-Path "env")) {
    Write-Info "Creating Python virtual environment in .\env ..."
    & $PyCmd @PyArgs -m venv env
    Write-Ok "Virtual environment created."
} else {
    Write-Ok "Existing .\env virtual environment detected."
}

$VenvPy = Join-Path (Get-Location) "env\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Err "Could not locate $VenvPy."
    exit 1
}

# 5. Install Python dependencies (skip network if already satisfied)
$depsOk = $false
try {
    & $VenvPy -c "import google.genai, fastapi, uvicorn, dotenv, send2trash, qrcode, jdatetime, requests, multipart" 2>$null
    if ($LASTEXITCODE -eq 0) { $depsOk = $true }
} catch {}

if ($depsOk) {
    Write-Ok "Core dependencies already satisfied in .\env."
} else {
    Write-Info "Installing core dependencies (requirements.txt)..."
    & $VenvPy -m pip install --retries 10 --timeout 60 -r requirements.txt
    Write-Ok "Core dependencies installed."
}

# 6. Optional Local Whisper dependencies
if (-not $Whisper -and -not $Yes) {
    $wAns = Read-Host "Install optional offline Local Whisper dependencies too? [y/N]"
    if ($wAns -match "^[Yy]") { $Whisper = $true }
}

if ($Whisper) {
    Write-Info "Installing offline Local Whisper dependencies (requirements-whisper.txt)..."
    & $VenvPy -m pip install --retries 10 --timeout 60 -r requirements-whisper.txt
    Write-Ok "Local Whisper dependencies installed."
}

# 7. Initialize data/ and .env (non-destructive)
if (-not (Test-Path "data")) { New-Item -ItemType Directory -Path "data" | Out-Null }
if (-not (Test-Path ".env") -and (Test-Path ".env.example")) {
    Copy-Item ".env.example" ".env"
    Write-Ok "Created .env from .env.example (edit anytime or configure in the Web UI)."
} else {
    Write-Ok "Existing .env preserved (or .env.example not present)."
}

Write-Host ""
Write-Host "=========================================================="
Write-Host "  Installation Complete!"
Write-Host "=========================================================="
Write-Host "  Start manually anytime:"
Write-Host "    .\env\Scripts\python.exe run_dashboard.py"
Write-Host ""
Write-Host "  Web Studio URL:  http://localhost:8000"
Write-Host "  Initial PIN:     123456 (change in First-Run Setup Wizard)"
Write-Host "=========================================================="
Write-Host ""

if ($Start) {
    Write-Info "Launching Uni-Transcript Studio..."
    & $VenvPy run_dashboard.py
} elseif (-not $NoStart -and -not $Yes) {
    $sAns = Read-Host "Launch Uni-Transcript Studio now? [Y/n]"
    if ([string]::IsNullOrWhiteSpace($sAns) -or $sAns -match "^[Yy]") {
        & $VenvPy run_dashboard.py
    }
}
