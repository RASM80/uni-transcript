#!/usr/bin/env bash
# Uni-Transcript Studio — Single-Run Cross-Platform Installer
# Supports: Linux, macOS, and Windows (Git Bash / MSYS2 / WSL)
# Usage:
#   ./install.sh                 # Interactive install inside cloned repo
#   ./install.sh --whisper       # Also install offline Local Whisper engine
#   ./install.sh --start         # Install and launch Web Studio immediately
#   ./install.sh --no-start      # Install without launching or prompting
#   curl -fsSL https://raw.githubusercontent.com/RASM80/uni-transcript/main/install.sh | bash

set -euo pipefail

REPO_URL="https://github.com/RASM80/uni-transcript.git"
TARGET_DIR="uni-transcript"
INSTALL_WHISPER=0
AUTO_START="ask"   # ask | yes | no
NON_INTERACTIVE=0

while [ "$#" -gt 0 ]; do
    case "$1" in
        --whisper)
            INSTALL_WHISPER=1
            ;;
        --start)
            AUTO_START="yes"
            ;;
        --no-start)
            AUTO_START="no"
            ;;
        --yes|-y)
            NON_INTERACTIVE=1
            ;;
        --dir)
            shift
            if [ "$#" -eq 0 ]; then
                echo "Error: --dir requires a path argument." >&2
                exit 1
            fi
            TARGET_DIR="$1"
            ;;
        --help|-h)
            cat <<'EOF'
Uni-Transcript Studio Installer (Linux / macOS / Windows Git Bash)

Options:
  --whisper       Install optional offline Local Whisper dependencies
  --start         Launch the Web Studio automatically after installation
  --no-start      Do not launch or prompt to launch after installation
  --dir <path>    Target directory when cloning from outside the repo
  -y, --yes       Non-interactive mode (accept defaults)
  -h, --help      Show this help message
EOF
            exit 0
            ;;
        *)
            echo "Unknown option: $1 (use --help for usage)" >&2
            exit 1
            ;;
    esac
    shift
done

# Detect OS
UNAME_S="$(uname -s 2>/dev/null || echo Unknown)"
case "$UNAME_S" in
    MINGW*|MSYS*|CYGWIN*) OS_KIND="windows" ;;
    Darwin*)              OS_KIND="macos" ;;
    Linux*)               OS_KIND="linux" ;;
    *)                    OS_KIND="unix" ;;
esac

info()  { printf "\033[1;34m[INFO]\033[0m %s\n" "$*"; }
ok()    { printf "\033[1;32m[OK]\033[0m   %s\n" "$*"; }
warn()  { printf "\033[1;33m[WARN]\033[0m %s\n" "$*"; }
err()   { printf "\033[1;31m[ERR]\033[0m  %s\n" "$*" >&2; }

echo ""
echo "=========================================================="
echo "  Uni-Transcript Studio — Automated Setup ($OS_KIND)"
echo "=========================================================="
echo ""

# 1. Ensure we are inside the repository (clone if run standalone)
if [ ! -f "requirements.txt" ] || [ ! -f "run_dashboard.py" ]; then
    if ! command -v git >/dev/null 2>&1; then
        err "Git is required to clone the repository. Please install Git and retry."
        exit 1
    fi
    if [ -d "$TARGET_DIR/.git" ]; then
        info "Repository already exists in '$TARGET_DIR'. Entering directory..."
        cd "$TARGET_DIR"
    else
        info "Cloning Uni-Transcript Studio into '$TARGET_DIR'..."
        git clone "$REPO_URL" "$TARGET_DIR"
        cd "$TARGET_DIR"
    fi
fi
ok "Project directory: $(pwd)"

# 2. Locate Python 3.10+
PYTHON_BIN=()
check_python_cmd() {
    local cmd=("$@")
    if "${cmd[@]}" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
        PYTHON_BIN=("${cmd[@]}")
        return 0
    fi
    return 1
}

if command -v python3 >/dev/null 2>&1 && check_python_cmd python3; then
    :
elif command -v python >/dev/null 2>&1 && check_python_cmd python; then
    :
elif [ "$OS_KIND" = "windows" ] && command -v py >/dev/null 2>&1 && check_python_cmd py -3; then
    :
else
    err "Python 3.10 or newer is required."
    if [ "$OS_KIND" = "windows" ]; then
        echo "  Install via PowerShell: winget install -e --id Python.Python.3.12"
    elif [ "$OS_KIND" = "macos" ]; then
        echo "  Install via Homebrew:   brew install python@3.12"
    else
        echo "  Install via apt:        sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
    fi
    exit 1
fi

PY_VER="$("${PYTHON_BIN[@]}" -c "import sys; print('.'.join(map(str, sys.version_info[:3])))")"
ok "Found Python $PY_VER (${PYTHON_BIN[*]})"

# 3. Check FFmpeg & FFprobe
if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then
    ok "Found FFmpeg & FFprobe"
else
    warn "FFmpeg / FFprobe not found on PATH (required for audio filtering and chunking)."
    if [ "$OS_KIND" = "windows" ]; then
        if command -v winget >/dev/null 2>&1 && [ "$NON_INTERACTIVE" -eq 0 ] && [ -t 0 ]; then
            read -r -p "Install FFmpeg automatically with winget? [Y/n] " ans
            if [ -z "$ans" ] || [ "$ans" = "y" ] || [ "$ans" = "Y" ]; then
                winget install -e --id Gyan.FFmpeg || warn "winget FFmpeg install did not complete; you can install it manually later."
            fi
        else
            echo "  Install later via PowerShell: winget install Gyan.FFmpeg"
        fi
    elif [ "$OS_KIND" = "macos" ]; then
        echo "  Install via Homebrew: brew install ffmpeg"
    else
        echo "  Install via apt:      sudo apt update && sudo apt install -y ffmpeg"
    fi
fi

# 4. Create virtual environment (env/)
if [ ! -d "env" ]; then
    info "Creating Python virtual environment in ./env ..."
    "${PYTHON_BIN[@]}" -m venv env
    ok "Virtual environment created."
else
    ok "Existing ./env virtual environment detected."
fi

if [ -x "env/Scripts/python.exe" ]; then
    VENV_PY="env/Scripts/python.exe"
elif [ -x "env/bin/python" ]; then
    VENV_PY="env/bin/python"
else
    err "Could not locate Python executable inside ./env."
    exit 1
fi

# 5. Install Python dependencies (skip network if already satisfied)
if "$VENV_PY" -c "import google.genai, fastapi, uvicorn, dotenv, send2trash, qrcode, jdatetime, requests, multipart" >/dev/null 2>&1; then
    ok "Core dependencies already satisfied in ./env."
else
    info "Installing core dependencies (requirements.txt)..."
    "$VENV_PY" -m pip install --retries 10 --timeout 60 -r requirements.txt
    ok "Core dependencies installed."
fi

# 6. Optional Local Whisper dependencies
if [ "$INSTALL_WHISPER" -eq 0 ] && [ "$NON_INTERACTIVE" -eq 0 ] && [ -t 0 ]; then
    read -r -p "Install optional offline Local Whisper dependencies too? [y/N] " w_ans
    if [ "$w_ans" = "y" ] || [ "$w_ans" = "Y" ]; then
        INSTALL_WHISPER=1
    fi
fi

if [ "$INSTALL_WHISPER" -eq 1 ]; then
    info "Installing offline Local Whisper dependencies (requirements-whisper.txt)..."
    "$VENV_PY" -m pip install --retries 10 --timeout 60 -r requirements-whisper.txt
    ok "Local Whisper dependencies installed."
fi

# 7. Initialize data/ and .env (non-destructive)
mkdir -p data
if [ ! -f ".env" ] && [ -f ".env.example" ]; then
    cp .env.example .env
    ok "Created .env from .env.example (edit anytime or configure in the Web UI)."
else
    ok "Existing .env preserved (or .env.example not present)."
fi

echo ""
echo "=========================================================="
echo "  Installation Complete!"
echo "=========================================================="
echo "  Start manually anytime:"
if [ "$OS_KIND" = "windows" ]; then
    echo "    .\\env\\Scripts\\python.exe run_dashboard.py"
else
    echo "    ./env/bin/python run_dashboard.py"
fi
echo ""
echo "  Web Studio URL:  http://localhost:8000"
echo "  Initial PIN:     123456 (change in First-Run Setup Wizard)"
echo "=========================================================="
echo ""

if [ "$AUTO_START" = "yes" ]; then
    info "Launching Uni-Transcript Studio..."
    exec "$VENV_PY" run_dashboard.py
elif [ "$AUTO_START" = "ask" ] && [ "$NON_INTERACTIVE" -eq 0 ] && [ -t 0 ]; then
    read -r -p "Launch Uni-Transcript Studio now? [Y/n] " s_ans
    if [ -z "$s_ans" ] || [ "$s_ans" = "y" ] || [ "$s_ans" = "Y" ]; then
        exec "$VENV_PY" run_dashboard.py
    fi
fi
