#!/usr/bin/env bash
# build_macos.sh — Build GabaMic.app for macOS
#
# Usage:  ./build_macos.sh
# Output: dist/GabaMic.app
#
# Requirements: macOS 12+, Python 3.10–3.12, standard Xcode CLI tools
# (sips and iconutil ship with macOS — no extra installs needed).

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

echo "================================================"
echo "  Building GabaMic.app"
echo "================================================"
echo

# ── 1. Check Python version (3.10–3.12 only) ─────────────────────────────────
# Respect a PYTHON env var if already set (e.g. PYTHON=/opt/homebrew/bin/python3.11)
if [[ -z "${PYTHON:-}" ]]; then
    PYTHON=$(command -v python3 || true)
fi
if [[ -z "$PYTHON" ]]; then
    echo "ERROR: python3 not found. Install Python 3.10–3.12 from python.org." >&2
    exit 1
fi

PY_MAJOR=$("$PYTHON" -c "import sys; print(sys.version_info.major)")
PY_MINOR=$("$PYTHON" -c "import sys; print(sys.version_info.minor)")

if [[ "$PY_MAJOR" -ne 3 || "$PY_MINOR" -lt 10 || "$PY_MINOR" -gt 12 ]]; then
    echo "ERROR: Python 3.10–3.12 required (found ${PY_MAJOR}.${PY_MINOR})." >&2
    echo "  Install from: https://www.python.org/downloads/" >&2
    exit 1
fi
echo "Python ${PY_MAJOR}.${PY_MINOR} OK"

# ── 2. Create / activate .venv and install deps ───────────────────────────────
if [[ ! -f ".venv/bin/activate" ]]; then
    echo "Creating virtual environment..."
    "$PYTHON" -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate

echo "Installing dependencies..."
pip install --quiet -r requirements.txt
pip install --quiet pyinstaller pyinstaller-hooks-contrib
echo "Dependencies OK"

# ── 3. Convert GabaMic.png → GabaMic.icns ────────────────────────────────────
# Uses macOS built-in sips and iconutil — no extra tools required.
if [[ ! -f "GabaMic.icns" ]]; then
    echo "Converting GabaMic.png to GabaMic.icns..."

    ICONSET="GabaMic.iconset"
    mkdir -p "$ICONSET"

    # Generate all required resolutions from the source PNG
    sips -z 16   16   GabaMic.png --out "${ICONSET}/icon_16x16.png"       > /dev/null
    sips -z 32   32   GabaMic.png --out "${ICONSET}/icon_16x16@2x.png"    > /dev/null
    sips -z 32   32   GabaMic.png --out "${ICONSET}/icon_32x32.png"       > /dev/null
    sips -z 64   64   GabaMic.png --out "${ICONSET}/icon_32x32@2x.png"    > /dev/null
    sips -z 128  128  GabaMic.png --out "${ICONSET}/icon_128x128.png"     > /dev/null
    sips -z 256  256  GabaMic.png --out "${ICONSET}/icon_128x128@2x.png"  > /dev/null
    sips -z 256  256  GabaMic.png --out "${ICONSET}/icon_256x256.png"     > /dev/null
    sips -z 512  512  GabaMic.png --out "${ICONSET}/icon_256x256@2x.png"  > /dev/null
    sips -z 512  512  GabaMic.png --out "${ICONSET}/icon_512x512.png"     > /dev/null
    sips -z 1024 1024 GabaMic.png --out "${ICONSET}/icon_512x512@2x.png"  > /dev/null

    iconutil -c icns "$ICONSET" -o GabaMic.icns
    rm -rf "$ICONSET"
    echo "GabaMic.icns created"
else
    echo "GabaMic.icns already exists, skipping conversion"
fi

# ── 4. Build with PyInstaller ─────────────────────────────────────────────────
echo "Running PyInstaller..."
pyinstaller build_macos.spec --noconfirm

echo
echo "================================================"
echo "  Build complete!"
echo "================================================"
echo
echo "App bundle:  dist/GabaMic.app"
echo
echo "To install:  drag dist/GabaMic.app to /Applications"
echo
echo "Note: the app is NOT code-signed. On first open macOS may show a"
echo "Gatekeeper warning. Right-click the app and choose Open to bypass it."
echo "Or run:  xattr -cr dist/GabaMic.app"
echo
