#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "Setting up AirDesk for macOS..."

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 not found. Install Python 3.10+ from python.org or Homebrew (brew install python)."
    exit 1
fi

if [ ! -d ".venv-mac" ]; then
    python3 -m venv .venv-mac
fi

source .venv-mac/bin/activate
python3 -m pip install --upgrade pip
pip install -r requirements-mac.txt

# Optional: build macOS .icns icon from airdesk_icon.png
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

# Create double-clickable launcher
cat > AirDesk.command <<'EOF'
#!/usr/bin/env bash
cd "$(dirname "$0")"
source .venv-mac/bin/activate
exec python3 airdesk_mac.py
EOF
chmod +x AirDesk.command

echo ""
echo "Setup complete!"
echo "Launch AirDesk by double-clicking AirDesk.command or running: ./AirDesk.command"
echo ""
echo "IMPORTANT macOS Permissions (System Settings -> Privacy & Security):"
echo "  1. Camera        -> Allow Terminal / Python"
echo "  2. Accessibility -> Allow Terminal / Python (for cursor, clicks, scroll, Cmd+Tab)"
echo ""
echo "Optional brightness control: brew install brightness"
