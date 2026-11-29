#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ENTRY="$DESKTOP_DIR/maya.desktop"

mkdir -p "$DESKTOP_DIR"
cat > "$ENTRY" <<EOF
[Desktop Entry]
Type=Application
Name=Maya
GenericName=Voice Assistant
Comment=Realtime voice assistant
Exec=$ROOT/run.sh desktop
Path=$ROOT
Icon=$ROOT/packaging/maya.svg
Terminal=false
Categories=AudioVideo;Utility;
StartupNotify=true
EOF

chmod +x "$ENTRY" "$ROOT/run.sh"
update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
echo "Installed $ENTRY"
