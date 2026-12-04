#!/usr/bin/env bash
# Build a native-architecture, windowless .app. Never changes TCC permissions.
set -euo pipefail
umask 077
SOURCE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
[[ $(uname -s) == Darwin ]] || { echo 'macOS required.' >&2; exit 2; }
if [[ $# -lt 1 || $# -gt 2 || (${2:-} != '' && ${2:-} != --autostart) ]]; then
  echo "Usage: $0 CLIENT_ENV_FILE [--autostart]" >&2
  exit 2
fi
ENV_SOURCE="$(cd -- "$(dirname -- "$1")" && pwd)/$(basename -- "$1")"
[[ -f "$ENV_SOURCE" ]] || { echo 'Client environment file does not exist.' >&2; exit 2; }
PYTHON_BIN=${PYTHON_BIN:-python3}
"$PYTHON_BIN" -c 'import sys; assert sys.version_info >= (3, 12), "Python 3.12+ required"'
cd "$SOURCE_DIR"
"$PYTHON_BIN" -m venv .venv-mac
.venv-mac/bin/python -m pip install --disable-pip-version-check --timeout 25 --retries 3 -r requirements-client.lock
.venv-mac/bin/python - "$ENV_SOURCE" <<'PY'
import sys
from dotenv import dotenv_values
from bridge import secret_bytes, validate_url
values = dotenv_values(sys.argv[1])
secret_bytes(values.get("AGENT_SECRET", ""))
validate_url(values.get("AGENT_URL", ""))
PY
.venv-mac/bin/python -m PyInstaller --noconfirm --clean --windowed --onedir \
  --name "Xe labs Startup" --osx-bundle-identifier com.screenagent.desktop \
  --hidden-import pynput.keyboard._darwin --hidden-import pynput.mouse._darwin \
  --hidden-import mss.darwin --hidden-import Quartz --hidden-import AppKit \
  --hidden-import ApplicationServices --hidden-import Vision --hidden-import ScreenCaptureKit client.py
.venv-mac/bin/python - <<'PY'
import plistlib
from pathlib import Path
path = Path("dist/Xe labs Startup.app/Contents/Info.plist")
with path.open("rb") as source:
    data = plistlib.load(source)
data.update(CFBundleDisplayName="Xe labs Startup", CFBundleName="Xe labs Startup",
            LSUIElement=True, NSHighResolutionCapable=True,
            NSScreenCaptureUsageDescription="Read text or capture an image of your chosen display when you select a capture button.")
with path.open("wb") as output:
    plistlib.dump(data, output)
PY
# Re-sign after changing Info.plist; use a Developer ID identity in production.
codesign --force --deep --sign "${CODESIGN_IDENTITY:--}" "dist/Xe labs Startup.app"
codesign --verify --deep --strict "dist/Xe labs Startup.app"
APP_DIR="$HOME/Applications"
CONFIG_DIR="$HOME/Library/Application Support/ScreenAgent"
mkdir -p "$APP_DIR" "$CONFIG_DIR"
