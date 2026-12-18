#!/bin/sh
set -eu

LABEL="dev.runcat.ai-usage"
APP_NAME="RunCat AI Usage Monitor"
SUPPORT_ROOT="$HOME/Library/Application Support/RunCat AI Usage"
APP="$SUPPORT_ROOT/$APP_NAME.app"
LAUNCH_AGENT="$HOME/Library/LaunchAgents/$LABEL.plist"
DOMAIN="gui/$(id -u)"

for JOB in "$LABEL" "$LABEL.collector" "$LABEL.receiver"; do
    launchctl bootout "$DOMAIN/$JOB" >/dev/null 2>&1 || true
done
rm -f "$SUPPORT_ROOT/bin/otelcol-contrib"
rm -rf "$APP"

if [ "${1:-}" = "--purge" ]; then
    "${RUNCAT_AI_USAGE_PYTHON:-/usr/bin/python3}" -I - "$LAUNCH_AGENT" "$SUPPORT_ROOT/state" <<'PYTHON'
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import sys
from xml.parsers.expat import ExpatError

try:
    with open(sys.argv[1], "rb") as source:
        installed = plistlib.load(source).get("EnvironmentVariables", {})
except (OSError, ValueError, AttributeError, ExpatError):
    installed = {}

def directory(key, default):
    return Path(os.environ.get(key) or installed.get(key) or default).expanduser()

output = directory("RUNCAT_AI_USAGE_OUTPUT_DIR", Path.home() / "RunCatMetrics")
state = directory("RUNCAT_AI_USAGE_STATE_DIR", sys.argv[2])
try:
    recorded = json.loads((state / "profile-snapshots.json").read_text(encoding="utf-8"))
except (OSError, ValueError):
    recorded = {}
if isinstance(recorded, dict):
    for path in output.glob("claude-code-*.json"):
        if path.name in recorded and not path.is_symlink() and path.is_file():
            if hashlib.sha256(path.read_bytes()).hexdigest() == recorded[path.name]:
                path.unlink()
for name in ("claude-code.json", "codex.json", "github-copilot.json"):
    (output / name).unlink(missing_ok=True)
# Only the app's dedicated default directory is safe to remove recursively.
if state == Path(sys.argv[2]) and not state.is_symlink():
    if state.is_dir():
        shutil.rmtree(state)
else:
    print(f"Kept custom or linked state directory: {state}", file=sys.stderr)
    print("Review any remaining usage history, settings and cache before manual removal.", file=sys.stderr)
PYTHON
    rm -rf "$SUPPORT_ROOT/otel"
    rm -rf "$HOME/Library/Logs/RunCat AI Usage"
fi
for JOB in "$LABEL" "$LABEL.collector" "$LABEL.receiver"; do
    rm -f "$HOME/Library/LaunchAgents/$JOB.plist"
done

echo "Uninstalled $APP_NAME."
echo "Native agent OTel settings and ~/.local/bin/runcat-copilot were kept."
echo "Restore agent settings from their .runcat-backup-* files (preserve any later edits),"
echo "remove the runcat-copilot launcher if no longer needed, and restart the agents."
if [ "${1:-}" != "--purge" ]; then
    echo "Usage history and JSON snapshots were kept. Use --purge to remove them."
fi
