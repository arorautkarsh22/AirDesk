#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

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
pip install -r requirements-mac.txt pyinstaller

echo "=== 2/4 Building AirDesk.icns icon ==="
ICON_ARGS=()
if [ -f "airdesk_icon.png" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    ICONSET="AirDesk.iconset"
    rm -rf "$ICONSET" AirDesk.icns
    mkdir -p "$ICONSET"
    for sz in 16 32 128 256 512; do
        sips -z "$sz" "$sz" airdesk_icon.png --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
        sips -z "$((sz*2))" "$((sz*2))" airdesk_icon.png --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
    done
    iconutil -c icns "$ICONSET" -o AirDesk.icns || true
    rm -rf "$ICONSET"
fi
if [ -f "AirDesk.icns" ]; then
    ICON_ARGS+=(--icon "AirDesk.icns")
fi

echo "=== 3/4 Bundling AirDesk.app (macOS executable bundle) ==="
DATA_ARGS=()
if [ -f "airdesk_icon.png" ]; then DATA_ARGS+=(--add-data "airdesk_icon.png:."); fi
if [ -f "airdesk.py" ]; then DATA_ARGS+=(--add-data "airdesk.py:."); fi
if [ -f "face_landmarker.task" ]; then DATA_ARGS+=(--add-data "face_landmarker.task:."); fi
if [ -f "hand_landmarker.task" ]; then DATA_ARGS+=(--add-data "hand_landmarker.task:."); fi

pyinstaller \
    --noconfirm \
    --clean \
    --windowed \
    --name "AirDesk" \
    --collect-all mediapipe \
    --collect-all cv2 \
    --hidden-import Quartz \
    --hidden-import pynput \
    "${ICON_ARGS[@]}" \
    "${DATA_ARGS[@]}" \
    airdesk_mac.py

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
