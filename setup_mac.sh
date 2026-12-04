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
chmod 700 "$CONFIG_DIR"
if [[ -e "$APP_DIR/Xe labs Startup.app" ]]; then
  echo "Existing $APP_DIR/Xe labs Startup.app found; quit it and move it aside before installing this build." >&2
  exit 1
fi
ditto "dist/Xe labs Startup.app" "$APP_DIR/Xe labs Startup.app"
if [[ "$ENV_SOURCE" != "$CONFIG_DIR/.env" ]]; then
  install -m 600 "$ENV_SOURCE" "$CONFIG_DIR/.env"
else
  chmod 600 "$CONFIG_DIR/.env"
fi
if [[ ${2:-} == --autostart ]]; then
  .venv-mac/bin/python - <<'PY'
import plistlib
from pathlib import Path
home = Path.home()
directory = home / "Library/LaunchAgents"
directory.mkdir(parents=True, exist_ok=True)
path = directory / "com.screenagent.desktop.plist"
with path.open("wb") as output:
    plistlib.dump({"Label": "com.screenagent.desktop",
                  "ProgramArguments": [str(home / "Applications/Xe labs Startup.app/Contents/MacOS/Xe labs Startup")],
                  "RunAtLoad": True, "ProcessType": "Background", "ThrottleInterval": 30}, output)
path.chmod(0o600)
PY
fi
cat <<'TEXT'
Installed ~/Applications/Xe labs Startup.app.
In System Settings > Privacy & Security, add/enable this app under:
  1. Screen & System Audio Recording / Screen Recording (screen only is needed).
  2. Device Control and Data Access (called Accessibility on older macOS versions).
  3. Input Monitoring, if macOS lists or requests it for this build.
Quit and relaunch after granting permissions; macOS cannot grant these silently.
Default shortcut: Command+F8 (also accepts Command+the Play/Pause key).
Start without activation: open -g "$HOME/Applications/Xe labs Startup.app"
If --autostart was selected, it starts at the next login. To load it now:
  launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.screenagent.desktop.plist"
Stop via Activity Monitor (Xe labs Startup), or: pkill -x "Xe labs Startup"
Diagnostic log: ~/Library/Application Support/ScreenAgent/client.log
TEXT
