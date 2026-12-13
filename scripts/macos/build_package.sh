#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
cd "$ROOT"

echo "=== 1/4 Preparing macOS virtual environment ==="
if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 not found. Install Python 3.10+ first."
    exit 1
fi

if [ ! -d ".venv-mac" ]; then
    python3 -m venv .venv-mac
fi
source .venv-mac/bin/activate
python3 -m pip install --upgrade pip
pip install -r requirements/macos.txt pyinstaller

echo "=== 2/4 Building AirDesk.icns icon ==="
ICON_ARGS=()
if [ -f "assets/airdesk_icon.png" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    ICONSET="AirDesk.iconset"
    rm -rf "$ICONSET" assets/AirDesk.icns
    mkdir -p "$ICONSET"
    for sz in 16 32 128 256 512; do
        sips -z "$sz" "$sz" assets/airdesk_icon.png --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
        sips -z "$((sz*2))" "$((sz*2))" assets/airdesk_icon.png --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
    done
    iconutil -c icns "$ICONSET" -o assets/AirDesk.icns || true
    rm -rf "$ICONSET"
fi
if [ -f "assets/AirDesk.icns" ]; then
    ICON_ARGS+=(--icon "assets/AirDesk.icns")
fi

echo "=== 3/4 Bundling AirDesk.app (macOS executable bundle) ==="
DATA_ARGS=()
if [ -f "assets/airdesk_icon.png" ]; then DATA_ARGS+=(--add-data "assets/airdesk_icon.png:."); fi
if [ -f "src/engine/airdesk.py" ]; then DATA_ARGS+=(--add-data "src/engine/airdesk.py:."); fi
if [ -f "models/face_landmarker.task" ]; then DATA_ARGS+=(--add-data "models/face_landmarker.task:."); fi
if [ -f "models/hand_landmarker.task" ]; then DATA_ARGS+=(--add-data "models/hand_landmarker.task:."); fi

pyinstaller \
    --noconfirm \
    --clean \
    --windowed \
    --name "AirDesk" \
    --paths "src/engine" \
    --collect-data mediapipe \
    --collect-binaries mediapipe \
    --collect-submodules mediapipe.tasks \
    --hidden-import airdesk \
    --hidden-import cv2 \
    --hidden-import numpy \
    --hidden-import Quartz \
    --hidden-import pynput \
    --exclude-module torch \
    --exclude-module torchvision \
    --exclude-module torchaudio \
    --exclude-module matplotlib \
    --exclude-module scipy \
    --exclude-module pandas \
    "${ICON_ARGS[@]}" \
    "${DATA_ARGS[@]}" \
    src/gui/macos/airdesk_mac.py

echo "=== 4/4 Packaging dist/AirDesk-macOS.zip ==="
rm -f dist/AirDesk-macOS.zip
(cd dist && zip -r -y "AirDesk-macOS.zip" "AirDesk.app")

echo ""
echo "Done! macOS package ready:"
echo "  App: dist/AirDesk.app"
echo "  Zip: dist/AirDesk-macOS.zip"
echo ""
echo "Reminder: Grant Camera and Accessibility permissions in"
echo "  System Settings -> Privacy & Security"
