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

# Retain the monitor's paths outside LaunchAgents for --purge, now or later.
# Never retain the collector plist, which may contain remote credentials.
SAVED_AGENT="$SUPPORT_ROOT/uninstalled-monitor.plist"
if [ -f "$LAUNCH_AGENT" ] && [ ! -L "$LAUNCH_AGENT" ]; then
    mkdir -p "$SUPPORT_ROOT"
    mv -f "$LAUNCH_AGENT" "$SAVED_AGENT"
fi
# Remove the launchd jobs before anything that can fail.
for JOB in "$LABEL" "$LABEL.collector" "$LABEL.receiver"; do
    rm -f "$HOME/Library/LaunchAgents/$JOB.plist"
done
STATUS=0
if [ "${1:-}" = "--purge" ]; then
    if "${RUNCAT_AI_USAGE_PYTHON:-/usr/bin/python3}" -I "$(dirname "$0")/state.py" purge "$SUPPORT_ROOT" "$SAVED_AGENT"; then
        rm -f "$SAVED_AGENT"
    else
        # Keep the saved paths so --purge can be retried.
        echo "Could not remove history and JSON snapshots. Run --purge again after fixing the error." >&2
        STATUS=1
    fi
    rm -rf "$SUPPORT_ROOT/otel"
    rm -rf "$HOME/Library/Logs/RunCat AI Usage"
fi

echo "Uninstalled $APP_NAME."
echo "Native agent OTel settings and ~/.local/bin/runcat-copilot were kept."
echo "Restore agent settings from their .runcat-backup-* files (preserve any later edits),"
echo "remove the runcat-copilot launcher if no longer needed, and restart the agents."
if [ "${1:-}" != "--purge" ]; then
    echo "Usage history and JSON snapshots were kept. Use --purge to remove them."
fi
exit "$STATUS"
